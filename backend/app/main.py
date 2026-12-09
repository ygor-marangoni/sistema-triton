import hashlib
import hmac
import logging
import re
from uuid import uuid4
from pathlib import Path
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated
from zoneinfo import ZoneInfo
import jwt
import httpx
from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.encoders import jsonable_encoder
from pwdlib import PasswordHash
from sqlalchemy import and_, or_, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from app.core.config import get_settings
from app.db.session import get_db
from app.models import CollectionRun, DemandRevision, EnergyTariff, Hydrometer, HydrometerOutorgaLink, HydrometerReading, LevelImageReview, LevelImageReviewRevision, LevelReading, LevelStation, ManagedDocument, MeteorologicalObservation, MeteorologicalStation, MonthlyDemand, NormalizedTelemetry, Outorga, Property, RecordRevision, Reservoir, StageVolumeCurve, User
from app.schemas import CurveIn, DocumentReviewIn, MeterEdit, PermitEdit, RecordStateIn
from app.services.stage_volume import interpolate_volume
from app.services.permit_pdf import MAX_PDF_BYTES, inspect_pdf
from app.schemas import AdminPropertyIn, AdminUserIn, AdminUserPatch, AneelTariffImportIn, CollectionRunOut, DemandOut, DemandPatch, HydrometerIn, HydrometerOut, HydrometerReadingIn, HydrometerReadingOut, LevelImageConfirmationOut, LevelImageReviewOut, LevelImageReviewRevisionOut, LevelImageSuggestionIn, LevelReadingIn, LevelReadingOut, LevelStationIn, LevelStationOut, LevelStationUpdate, LoginIn, MeteorologicalObservationOut, MeteorologicalStationIn, MeteorologicalStationOut, MeteorologyOut, MeteorologySyncIn, MeteorologySyncOut, OutorgaIn, OutorgaOut, PropertyIn, PropertyOut, PropertyPatch, RegisterIn, ReservoirIn, ReservoirMapOut, ReservoirOut, RulerCalibrationIn, TariffOut, UserOut
from app.services.domain import compare_month, energy_estimate, reservoir_volume, water_balance
from app.services.permit_links import resolve_link
from app.services.demo import demo_balance, demo_weather, is_demo_property
from app.services.evaporation import build_evaporation_dashboard, live_meteorology_jobs
from app.services.geometry import validate_polygon_kml as validate_kml_polygon
from app.integrations.inmet import InmetAdapter, InmetError, load_csv_schema
from app.scrappings.web_scrapping_tarifaCemig import AneelTariffError, CEMIG_TARIFFS_URL, SOURCE_URL as ANEEL_TARIFF_SOURCE_URL, fetch_cemig_application_rows, scrape_cemig_b2_rural_tariffs, tariff_flag_key
_default_fetch_cemig_application_rows = fetch_cemig_application_rows
from app.services.ruler_images import RulerImageError, calibrated_level, persist_original, resolve_private_image, sanitize_original_filename, validate_and_analyze_image

settings = get_settings()
password_hash = PasswordHash.recommended()
app = FastAPI(title="Sistema Triton API", version="0.1.0", description="Monitoramento de água para propriedades irrigadas. OpenAPI disponível em /docs.")
app.add_middleware(CORSMiddleware, allow_origins=settings.origins, allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"], allow_headers=["Content-Type"])


@app.exception_handler(SQLAlchemyError)
async def database_error_handler(request, exc: SQLAlchemyError):
    # PostgreSQL undefined column/table: the running schema is incompatible
    # with the application. Never include SQL, parameters or credentials here.
    original = getattr(exc, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if sqlstate in {"42703", "42P01"}:
        logging.getLogger(__name__).error("Banco incompatível com a versão da API (SQLSTATE %s).", sqlstate)
        return JSONResponse(status_code=503, content={"detail": "A estrutura do banco está desatualizada para esta versão do sistema. Contate o administrador."})
    logging.getLogger(__name__).error("Falha de banco de dados (%s).", type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Não foi possível acessar os dados. Tente novamente ou contate o administrador."})


def private_media_root() -> Path:
    directory = Path(settings.media_storage_directory)
    if not directory.is_absolute():
        directory = Path(__file__).resolve().parents[1] / directory
    return directory.resolve()


def _fernet():
    import base64
    key = hashlib.sha256(settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _cpf_fingerprint(cpf: str) -> str:
    return hmac.new(settings.secret_key.encode(), cpf.encode(), hashlib.sha256).hexdigest()


def _masked_cpf(user: User) -> str:
    try:
        cpf = _fernet().decrypt(user.cpf_encrypted.encode()).decode()
        return f"***.***.***-{cpf[-2:]}"
    except Exception:
        return "***.***.***-**"


def _user_out(user: User) -> dict:
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "is_active": user.is_active, "cpf_masked": _masked_cpf(user)}


def _make_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user.id), "iat": now, "exp": now + timedelta(hours=12)}, settings.secret_key, algorithm="HS256")


from fastapi import Request


def cookie_current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    raw = request.cookies.get(settings.cookie_name)
    if not raw:
        raise HTTPException(status_code=401, detail="Entre para continuar")
    try:
        payload = jwt.decode(raw, settings.secret_key, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise HTTPException(status_code=401, detail="Sessão inválida ou expirada")
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Conta indisponível")
    return user


CurrentUser = Annotated[User, Depends(cookie_current_user)]
Db = Annotated[Session, Depends(get_db)]


def ensure_property(db: Session, property_id: int, user: User) -> Property:
    prop = db.get(Property, property_id)
    if not prop or prop.is_archived or (user.role != "admin" and prop.owner_id != user.id):
        raise HTTPException(status_code=404, detail="Propriedade não encontrada")
    return prop


def ensure_reservoir(db: Session, reservoir_id: int, user: User) -> Reservoir:
    reservoir = db.get(Reservoir, reservoir_id)
    if not reservoir:
        raise HTTPException(status_code=404, detail="Reservatório não encontrado")
    ensure_property(db, reservoir.property_id, user)
    return reservoir


def ensure_level_station(db: Session, station_id: int, user: User) -> LevelStation:
    station = db.get(LevelStation, station_id)
    if not station:
        raise HTTPException(status_code=404, detail="Station not found")
    ensure_reservoir(db, station.reservoir_id, user)
    return station


def ensure_level_image_review(db: Session, review_id: int, user: User) -> LevelImageReview:
    review = db.get(LevelImageReview, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Image review not found")
    ensure_property(db, review.property_id, user)
    return review


def append_level_image_revision(db: Session, review: LevelImageReview, user: User, action_name: str, previous: dict, corrected: dict) -> None:
    db.add(LevelImageReviewRevision(
        review_id=review.id,
        user_id=user.id,
        action=action_name,
        previous_values=previous,
        corrected_values=corrected,
    ))


def mark_image_review_pending(review: LevelImageReview, db: Session) -> None:
    if review.status == "confirmed":
        reading = db.scalar(select(LevelReading).where(LevelReading.image_review_id == review.id))
        if reading:
            reading.quality = "inconclusiva: revisao reaberta; confirme a correcao"
    review.status = "pending_review"
    review.confirmed_level_m = None
    review.reviewed_by_id = None
    review.reviewed_at = None


def ensure_outorga(db: Session, outorga_id: int, user: User) -> Outorga:
    outorga = db.get(Outorga, outorga_id)
    if not outorga:
        raise HTTPException(status_code=404, detail="Outorga não encontrada")
    ensure_property(db, outorga.property_id, user)
    return outorga


def append_record_revision(db, user, property_id, record_type, record_id, action, previous, new):
    db.add(RecordRevision(property_id=property_id, user_id=user.id, record_type=record_type,
                          record_id=record_id, action=action, previous_values=jsonable_encoder(previous),
                          new_values=jsonable_encoder(new)))


def property_view(prop: Property) -> dict:
    return {"id": prop.id, "owner_id": prop.owner_id, "name": prop.name, "cep": prop.cep, "city": prop.city, "state": prop.state, "latitude": prop.latitude, "longitude": prop.longitude, "has_boundary": bool(prop.boundary_kml), "is_archived": prop.is_archived, "archived_at": prop.archived_at, "created_at": prop.created_at}


def validate_polygon_kml(kml: str):
    try:
        validate_kml_polygon(kml)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/health")
def health(db: Db):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Banco de dados indisponível")
    return {"status": "ok", "service": "triton-api", "database": "connected"}


def _weather_mapping_status() -> tuple[bool, str, list[str]]:
    try:
        schema = load_csv_schema(settings.inmet_csv_schema_json)
        return True, "Mapeamento do arquivo oficial configurado.", sorted(schema.variables)
    except InmetError as exc:
        return False, str(exc), []


@app.put("/properties/{property_id}/meteorology/station", response_model=MeteorologicalStationOut)
def configure_meteorological_station(property_id: int, data: MeteorologicalStationIn, db: Db, user: CurrentUser):
    ensure_property(db, property_id, user)
    records = list(db.scalars(select(MeteorologicalStation).where(MeteorologicalStation.property_id == property_id, MeteorologicalStation.source == "INMET")))
    station = next((item for item in records if item.station_code == data.station_code), None)
    if station is None:
        station = MeteorologicalStation(property_id=property_id, source="INMET", station_code=data.station_code)
        db.add(station)
    for item in records:
        item.is_active = item.id == station.id if station.id is not None else False
    station.name = data.name.strip()
    station.city = data.city.strip() if data.city else None
    station.state = data.state.upper() if data.state else None
    station.latitude = data.latitude
    station.longitude = data.longitude
    station.is_active = True
    db.commit()
    db.refresh(station)
    return station


@app.get("/properties/{property_id}/meteorology", response_model=MeteorologyOut)
def get_meteorology(property_id: int, db: Db, user: CurrentUser, skip: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=500)):
    prop = ensure_property(db, property_id, user)
    if is_demo_property(settings, user, prop):
        result = demo_weather(property_id)
        result["recent_observations"] = result["recent_observations"][skip:skip + limit]
        return result
    station = db.scalar(select(MeteorologicalStation).where(MeteorologicalStation.property_id == property_id, MeteorologicalStation.source == "INMET", MeteorologicalStation.is_active.is_(True)).order_by(MeteorologicalStation.id.desc()))
    configured, configuration_message, configured_variables = _weather_mapping_status()
    if station is None:
        return {"station": None, "configured": configured, "configuration_message": configuration_message, "configured_variables": configured_variables, "latest_observations": [], "recent_observations": [], "last_observation_at": None, "last_collected_at": None, "last_collection": None}
    query = select(MeteorologicalObservation).where(MeteorologicalObservation.property_id == property_id, MeteorologicalObservation.station_id == station.id, MeteorologicalObservation.is_valid.is_(True))
    recent = list(db.scalars(query.order_by(MeteorologicalObservation.observed_at.desc(), MeteorologicalObservation.id.desc()).offset(skip).limit(limit)))
    latest_by_variable: dict[str, MeteorologicalObservation] = {}
    for variable in ("temperature_air", "relative_humidity", "wind_speed", "wind_direction", "precipitation", "solar_radiation"):
        item = db.scalar(query.where(MeteorologicalObservation.variable == variable).order_by(MeteorologicalObservation.observed_at.desc(), MeteorologicalObservation.id.desc()).limit(1))
        if item:
            latest_by_variable[variable] = item
    latest = list(latest_by_variable.values())
    last_collection = db.scalar(select(CollectionRun).where(CollectionRun.property_id == property_id, CollectionRun.station_id == station.id, CollectionRun.source == "INMET").order_by(CollectionRun.started_at.desc()).limit(1))
    return {
        "station": station,
        "configured": configured,
        "configuration_message": configuration_message,
        "configured_variables": configured_variables,
        "latest_observations": latest,
        "recent_observations": recent,
        "last_observation_at": max((item.observed_at for item in latest), default=None),
        "last_collected_at": max((item.collected_at for item in latest), default=None),
        "last_collection": last_collection,
    }


@app.post("/properties/{property_id}/meteorology/sync", response_model=MeteorologySyncOut)
def synchronize_meteorology(property_id: int, data: MeteorologySyncIn, db: Db, user: CurrentUser):
    ensure_property(db, property_id, user)
    station = db.scalar(select(MeteorologicalStation).where(MeteorologicalStation.property_id == property_id, MeteorologicalStation.source == "INMET", MeteorologicalStation.is_active.is_(True)).order_by(MeteorologicalStation.id.desc()))
    if station is None:
        raise HTTPException(status_code=409, detail="Cadastre a estação INMET da propriedade antes de sincronizar")
    current_year = datetime.now(timezone.utc).year
    if data.year > current_year:
        raise HTTPException(status_code=422, detail="O ano solicitado ainda não ocorreu")
    started_at = datetime.now(timezone.utc)
    run = CollectionRun(property_id=property_id, station_id=station.id, source="INMET", requested_year=data.year, started_at=started_at, status="running", imported_count=0)
    db.add(run)
    db.commit()
    db.refresh(run)
    try:
        schema = load_csv_schema(settings.inmet_csv_schema_json)
        adapter = InmetAdapter(schema, timeout_seconds=settings.inmet_timeout_seconds, cache_ttl_seconds=settings.inmet_cache_ttl_seconds, max_archive_bytes=settings.inmet_max_archive_bytes, max_uncompressed_bytes=settings.inmet_max_uncompressed_bytes)
        observations = adapter.collect(data.year, station.station_code)
        values = [{
            "property_id": property_id,
            "station_id": station.id,
            "source": "INMET",
            "station_code": station.station_code,
            "variable": item.variable,
            "value": item.value,
            "unit": item.unit,
            "observed_at": item.observed_at,
            "collected_at": item.collected_at,
            "is_valid": True,
            "quality": item.quality,
        } for item in observations]
        inserted_count = 0
        if values:
            dialect = db.get_bind().dialect.name
            if dialect == "postgresql":
                statement = pg_insert(MeteorologicalObservation).values(values).on_conflict_do_nothing(constraint="uq_weather_property_station_observation")
            elif dialect == "sqlite":
                statement = sqlite_insert(MeteorologicalObservation).values(values).on_conflict_do_nothing(index_elements=["property_id", "station_id", "variable", "observed_at"])
            else:
                raise InmetError("Banco sem suporte à gravação idempotente habilitado para esta integração.")
            # psycopg may report rowcount=-1 for INSERT ... ON CONFLICT;
            # count returned IDs so the import summary reflects actual inserts.
            result = db.execute(statement.returning(MeteorologicalObservation.id))
            inserted_count = len(result.scalars().all())
        last_valid_at = max((item.observed_at for item in observations), default=None)
        run.status = "success"
        run.message = "Arquivo validado; sem valores meteorológicos válidos para esta estação/ano." if not observations else "Arquivo oficial processado; observações brutas preservadas sem validação meteorológica."
        run.imported_count = inserted_count
        run.last_valid_at = last_valid_at
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": run.status, "imported_count": inserted_count, "message": run.message, "last_valid_at": last_valid_at}
    except InmetError as exc:
        db.rollback()
        run = db.get(CollectionRun, run.id)
        run.status = "failed"
        run.message = str(exc)
        run.imported_count = 0
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": run.status, "imported_count": 0, "message": run.message, "last_valid_at": run.last_valid_at}


@app.post("/auth/register", status_code=201, response_model=UserOut)
def register(data: RegisterIn, response: Response, db: Db):
    if data.email.lower() == "demo@example.com":
        raise HTTPException(status_code=409, detail="E-mail reservado para demonstração local")
    user = User(name=data.name.strip(), email=data.email.lower(), password_hash=password_hash.hash(data.password),
                cpf_encrypted=_fernet().encrypt(data.cpf.encode()).decode(), cpf_fingerprint=_cpf_fingerprint(data.cpf),
                business_address=data.business_address.strip(), role="user")
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="E-mail ou CPF já cadastrado")
    db.refresh(user)
    response.set_cookie(settings.cookie_name, _make_token(user), httponly=True, secure=settings.cookie_secure, samesite="lax", max_age=43200, path="/")
    return _user_out(user)


@app.post("/auth/login", response_model=UserOut)
def login(data: LoginIn, response: Response, db: Db):
    user = db.scalar(select(User).where(User.email == data.email.lower()))
    if not user or not user.is_active or not password_hash.verify(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="E-mail ou senha inválidos")
    response.set_cookie(settings.cookie_name, _make_token(user), httponly=True, secure=settings.cookie_secure, samesite="lax", max_age=43200, path="/")
    return _user_out(user)


@app.post("/auth/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(settings.cookie_name, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax")
    response.status_code = 204
    return response


@app.get("/auth/me", response_model=UserOut)
def me(user: CurrentUser):
    return _user_out(user)


@app.get("/auth/session")
def session_status(request: Request, db: Db):
    try:
        user = cookie_current_user(request, db)
    except HTTPException as exc:
        if exc.status_code == 401:
            return {"authenticated": False, "user": None}
        raise
    return {"authenticated": True, "user": _user_out(user)}


@app.get("/properties", response_model=list[PropertyOut])
def list_properties(db: Db, user: CurrentUser, include_archived: bool = False, skip: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
    stmt = select(Property).options(selectinload(Property.reservoirs)).order_by(Property.created_at.desc(), Property.id.desc()).offset(skip).limit(limit)
    if user.role != "admin":
        stmt = stmt.where(Property.owner_id == user.id)
    if not include_archived:
        stmt = stmt.where(Property.is_archived.is_(False))
    return [property_view(p) for p in db.scalars(stmt).all()]


@app.post("/properties", status_code=201, response_model=PropertyOut)
def create_property(data: PropertyIn, db: Db, user: CurrentUser):
    if data.boundary_kml:
        validate_polygon_kml(data.boundary_kml)
    values = data.model_dump()
    values["state"] = values["state"].upper()
    prop = Property(**values, owner_id=user.id)
    db.add(prop); db.commit(); db.refresh(prop)
    return property_view(prop)


@app.get("/properties/{property_id}", response_model=PropertyOut)
def get_property(property_id: int, db: Db, user: CurrentUser):
    prop = ensure_property(db, property_id, user)
    return property_view(prop)


@app.get("/properties/{property_id}/map-geometry")
def get_property_map_geometry(property_id: int, db: Db, user: CurrentUser):
    prop = ensure_property(db, property_id, user)
    return {"property_id": prop.id, "boundary_kml": prop.boundary_kml}


@app.patch("/properties/{property_id}", response_model=PropertyOut)
def edit_property(property_id: int, data: PropertyPatch, db: Db, user: CurrentUser):
    prop = ensure_property(db, property_id, user)
    values = data.model_dump(exclude_unset=True)
    if values.get("boundary_kml"):
        validate_polygon_kml(values["boundary_kml"])
    if "latitude" in values or "longitude" in values:
        prop.latitude = values.get("latitude")
        prop.longitude = values.get("longitude")
    for key, value in values.items():
        if key not in {"latitude", "longitude"} and value is not None:
            setattr(prop, key, value.upper() if key == "state" else value)
    db.commit(); db.refresh(prop)
    return property_view(prop)


@app.delete("/properties/{property_id}", status_code=204)
def delete_property(property_id: int, db: Db, user: CurrentUser):
    prop = db.get(Property, property_id)
    if not prop or prop.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Propriedade não encontrada")
    if not prop.is_archived:
        previous = {"is_archived": prop.is_archived, "archived_at": prop.archived_at}
        prop.is_archived = True
        prop.archived_at = datetime.now(timezone.utc)
        append_record_revision(db, user, prop.id, "property", prop.id, "archive", previous,
                               {"is_archived": prop.is_archived, "archived_at": prop.archived_at})
        db.commit()


@app.post("/properties/{property_id}/restore", response_model=PropertyOut)
def restore_property(property_id: int, db: Db, user: CurrentUser):
    prop = db.get(Property, property_id)
    if not prop or prop.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Propriedade não encontrada")
    if prop.is_archived:
        previous = {"is_archived": prop.is_archived, "archived_at": prop.archived_at}
        prop.is_archived = False
        prop.archived_at = None
        append_record_revision(db, user, prop.id, "property", prop.id, "restore", previous,
                               {"is_archived": prop.is_archived, "archived_at": prop.archived_at})
    db.commit()
    db.refresh(prop)
    return property_view(prop)


@app.get("/admin/users")
def admin_list_users(db: Db, user: CurrentUser, skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    if user.role != "admin": raise HTTPException(status_code=403, detail="Acesso restrito ao administrador")
    return [_user_out(u) for u in db.scalars(select(User).order_by(User.id).offset(skip).limit(limit)).all()]


@app.post("/admin/users", status_code=201)
def admin_create_user(data: AdminUserIn, db: Db, user: CurrentUser):
    if user.role != "admin": raise HTTPException(status_code=403, detail="Acesso restrito ao administrador")
    if data.email.lower() == "demo@example.com":
        raise HTTPException(status_code=409, detail="E-mail reservado para demonstração local")
    new_user = User(name=data.name.strip(), email=data.email.lower(), password_hash=password_hash.hash(data.password),
                    cpf_encrypted=_fernet().encrypt(data.cpf.encode()).decode(), cpf_fingerprint=_cpf_fingerprint(data.cpf),
                    business_address=data.business_address.strip(), role=data.role, is_active=data.is_active)
    db.add(new_user)
    try: db.commit()
    except IntegrityError:
        db.rollback(); raise HTTPException(status_code=409, detail="E-mail ou CPF já cadastrado")
    db.refresh(new_user); return _user_out(new_user)


@app.patch("/admin/users/{user_id}")
def admin_patch_user(user_id: int, data: AdminUserPatch, db: Db, user: CurrentUser):
    if user.role != "admin": raise HTTPException(status_code=403, detail="Acesso restrito ao administrador")
    target = db.get(User, user_id)
    if not target: raise HTTPException(status_code=404, detail="Usuário não encontrado")
    for key, value in data.model_dump(exclude_unset=True).items():
        if value is not None: setattr(target, key, value)
    db.commit(); db.refresh(target); return _user_out(target)


@app.post("/admin/properties", status_code=201, response_model=PropertyOut)
def admin_create_property(data: AdminPropertyIn, db: Db, user: CurrentUser):
    if user.role != "admin": raise HTTPException(status_code=403, detail="Acesso restrito ao administrador")
    owner = db.get(User, data.owner_id)
    if not owner: raise HTTPException(status_code=404, detail="Usuário responsável não encontrado")
    values = data.model_dump(exclude={"owner_id"})
    if values.get("boundary_kml"): validate_polygon_kml(values["boundary_kml"])
    values["state"] = values["state"].upper()
    prop = Property(**values, owner_id=owner.id); db.add(prop); db.commit(); db.refresh(prop); return property_view(prop)


@app.get("/properties/{property_id}/reservoirs", response_model=list[ReservoirOut])
def list_reservoirs(property_id: int, db: Db, user: CurrentUser):
    ensure_property(db, property_id, user)
    return db.scalars(select(Reservoir).where(Reservoir.property_id == property_id).order_by(Reservoir.id)).all()


@app.post("/properties/{property_id}/reservoirs", status_code=201, response_model=ReservoirOut)
def create_reservoir(property_id: int, data: ReservoirIn, db: Db, user: CurrentUser):
    ensure_property(db, property_id, user); validate_polygon_kml(data.geometry_kml)
    reservoir = Reservoir(property_id=property_id, **data.model_dump())
    db.add(reservoir); db.commit(); db.refresh(reservoir)
    return reservoir


@app.get("/reservoirs/{reservoir_id}", response_model=ReservoirOut)
def get_reservoir(reservoir_id: int, db: Db, user: CurrentUser):
    return ensure_reservoir(db, reservoir_id, user)


@app.get("/reservoirs/{reservoir_id}/map-geometry", response_model=ReservoirMapOut)
def get_reservoir_map_geometry(reservoir_id: int, db: Db, user: CurrentUser):
    reservoir = ensure_reservoir(db, reservoir_id, user)
    return {"id": reservoir.id, "property_id": reservoir.property_id, "name": reservoir.name, "geometry_kml": reservoir.geometry_kml}


@app.get("/properties/{property_id}/outorgas", response_model=list[OutorgaOut])
def list_outorgas(property_id: int, db: Db, user: CurrentUser, skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
    ensure_property(db, property_id, user)
    return db.scalars(select(Outorga).options(selectinload(Outorga.demands)).where(Outorga.property_id == property_id).order_by(Outorga.valid_until.desc(), Outorga.id.desc()).offset(skip).limit(limit)).all()


@app.get("/outorgas", response_model=list[OutorgaOut])
def list_all_outorgas(db: Db, user: CurrentUser, skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    stmt = select(Outorga).options(selectinload(Outorga.demands)).join(Property).order_by(Outorga.id.desc()).offset(skip).limit(limit)
    if user.role != "admin": stmt = stmt.where(Property.owner_id == user.id)
    return db.scalars(stmt).all()


@app.post("/outorgas", status_code=201, response_model=OutorgaOut)
def create_outorga(data: OutorgaIn, db: Db, user: CurrentUser):
    ensure_property(db, data.property_id, user)
    doc = None
    if data.document_id is not None:
        doc = db.get(ManagedDocument, data.document_id)
        if not doc or doc.property_id != data.property_id:
            raise HTTPException(status_code=404, detail="Documento de outorga não encontrado nesta propriedade")
    values = data.model_dump(exclude={"demands", "document_id"})
    values["state"] = values["state"].upper()
    outorga = Outorga(**values)
    outorga.demands = [MonthlyDemand(**d.model_dump()) for d in data.demands]
    db.add(outorga); db.flush()
    if doc is not None:
        doc.outorga_id = outorga.id
    append_record_revision(db, user, outorga.property_id, "outorga", outorga.id, "create", {}, data.model_dump())
    db.commit(); db.refresh(outorga)
    return outorga


@app.get("/outorgas/{outorga_id}", response_model=OutorgaOut)
def get_outorga(outorga_id: int, db: Db, user: CurrentUser):
    outorga = ensure_outorga(db, outorga_id, user)
    return db.scalar(select(Outorga).options(selectinload(Outorga.demands)).where(Outorga.id == outorga.id))


@app.get("/outorgas/{outorga_id}/monthly-demands", response_model=list[DemandOut])
def get_demands(outorga_id: int, db: Db, user: CurrentUser):
    outorga = ensure_outorga(db, outorga_id, user)
    return db.scalars(select(MonthlyDemand).where(MonthlyDemand.outorga_id == outorga.id).order_by(MonthlyDemand.month)).all()


@app.patch("/outorgas/{outorga_id}/monthly-demands/{month}", response_model=DemandOut)
def patch_demand(outorga_id: int, month: int, data: DemandPatch, db: Db, user: CurrentUser):
    outorga = ensure_outorga(db, outorga_id, user)
    demand = db.scalar(select(MonthlyDemand).where(MonthlyDemand.outorga_id == outorga.id, MonthlyDemand.month == month))
    if not demand: raise HTTPException(status_code=404, detail="Demanda mensal não encontrada")
    if data.max_flow_m3_h == 0 and (data.daily_hours or data.authorized_days or data.monthly_volume_m3):
        raise HTTPException(status_code=422, detail="Vazão zero exige horas, dias e volume zero")
    if data.monthly_volume_m3 != data.max_flow_m3_h * data.daily_hours * data.authorized_days:
        raise HTTPException(status_code=422, detail="Volume mensal deve ser igual a vazão × horas × dias autorizados")
    previous = {k: str(getattr(demand, k)) for k in ("max_flow_m3_h", "daily_hours", "authorized_days", "monthly_volume_m3")}
    corrected = {k: str(v) for k, v in data.model_dump().items()}
    db.add(DemandRevision(demand_id=demand.id, user_id=user.id, previous_values=previous, corrected_values=corrected))
    for key, value in data.model_dump().items(): setattr(demand, key, value)
    db.commit(); db.refresh(demand)
    return demand


@app.get("/outorgas/{outorga_id}/monthly-demands/{month}/history")
def demand_history(outorga_id: int, month: int, db: Db, user: CurrentUser):
    outorga = ensure_outorga(db, outorga_id, user)
    demand = db.scalar(select(MonthlyDemand).where(MonthlyDemand.outorga_id == outorga.id, MonthlyDemand.month == month))
    if not demand: raise HTTPException(status_code=404, detail="Demanda mensal não encontrada")
    revisions = db.scalars(select(DemandRevision).where(DemandRevision.demand_id == demand.id).order_by(DemandRevision.created_at.desc())).all()
    return [{"id": revision.id, "user_id": revision.user_id, "previous_values": revision.previous_values, "corrected_values": revision.corrected_values, "created_at": revision.created_at} for revision in revisions]


@app.get("/hydrometers", response_model=list[HydrometerOut])
def list_hydrometers(db: Db, user: CurrentUser, property_id: int | None = None, skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
    stmt = select(Hydrometer).join(Reservoir).join(Property).order_by(Hydrometer.id)
    if user.role != "admin": stmt = stmt.where(Property.owner_id == user.id)
    if property_id is not None:
        ensure_property(db, property_id, user); stmt = stmt.where(Property.id == property_id)
    return db.scalars(stmt.offset(skip).limit(limit)).all()


@app.post("/hydrometers", status_code=201, response_model=HydrometerOut)
def create_hydrometer(data: HydrometerIn, db: Db, user: CurrentUser):
    reservoir = ensure_reservoir(db, data.reservoir_id, user)
    if data.outorga_id is not None:
        outorga = ensure_outorga(db, data.outorga_id, user)
        if outorga.property_id != reservoir.property_id: raise HTTPException(status_code=422, detail="Outorga e hidrômetro devem pertencer à mesma propriedade")
        if not outorga.is_active: raise HTTPException(status_code=422, detail="A outorga está inativa")
        raise HTTPException(status_code=409, detail="O cadastro atual não registra vigência histórica; crie o hidrômetro e registre o vínculo temporal em /hydrometers/{id}/outorga-links.")
    if data.kind == "saída" and data.outorga_id is not None:
        raise HTTPException(status_code=422, detail="Hidrômetro de saída não recebe comparação de outorga")
    meter = Hydrometer(**data.model_dump()); db.add(meter); db.flush()
    append_record_revision(db, user, reservoir.property_id, "hydrometer", meter.id, "create", {}, data.model_dump())
    db.commit(); db.refresh(meter)
    return meter


@app.patch("/hydrometers/{hydrometer_id}/outorga/{outorga_id}", response_model=HydrometerOut)
def link_hydrometer_outorga(hydrometer_id: int, outorga_id: int, db: Db, user: CurrentUser):
    meter = db.get(Hydrometer, hydrometer_id)
    if not meter: raise HTTPException(status_code=404, detail="Hidrômetro não encontrado")
    reservoir = ensure_reservoir(db, meter.reservoir_id, user); outorga = ensure_outorga(db, outorga_id, user)
    if meter.kind != "entrada" or outorga.property_id != reservoir.property_id or not outorga.is_active or not meter.is_active:
        raise HTTPException(status_code=422, detail="Somente hidrômetro de entrada pode ser vinculado à outorga da mesma propriedade")
    raise HTTPException(status_code=409, detail="A associação sem vigência foi descontinuada. Registre o período em /hydrometers/{id}/outorga-links.")


def filter_reading_period(stmt, column, start: datetime | None, end: datetime | None):
    for value in (start, end):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise HTTPException(status_code=422, detail="Informe os limites do período com fuso horário")
    if start is not None and end is not None and start >= end:
        raise HTTPException(status_code=422, detail="O início deve ser anterior ao fim exclusivo")
    if start is not None:
        stmt = stmt.where(column >= start.astimezone(timezone.utc))
    if end is not None:
        stmt = stmt.where(column < end.astimezone(timezone.utc))
    return stmt


def _aware_utc(value):
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def readings_for_outorga_period(db, property_id, outorga_id, start, end):
    """Load only intervals for a permit with an explicit temporal assignment.

    Rows whose old current pointer matches are included solely as unresolved
    evidence so the comparison can report them as pending, never as measured.
    """
    result = []
    meters = db.scalars(select(Hydrometer).join(Reservoir).where(
        Reservoir.property_id == property_id, Hydrometer.kind == "entrada", Hydrometer.is_active.is_(True)
    ).order_by(Hydrometer.id)).all()
    start, end = _aware_utc(start), _aware_utc(end)
    for meter in meters:
        links = db.scalars(select(HydrometerOutorgaLink).where(HydrometerOutorgaLink.hydrometer_id == meter.id)
            .order_by(HydrometerOutorgaLink.valid_from_at)).all()
        normalized_links = [SimpleNamespace(id=link.id, outorga_id=link.outorga_id,
            valid_from_at=_aware_utc(link.valid_from_at), valid_until_at=_aware_utc(link.valid_until_at)) for link in links]
        stmt = select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id,
            or_(and_(HydrometerReading.interval_start_at.is_not(None), HydrometerReading.interval_start_at < end, HydrometerReading.observed_at > start),
                and_(HydrometerReading.interval_start_at.is_(None), HydrometerReading.observed_at >= start, HydrometerReading.observed_at < end)))
        # Registration order lets compare_month expose delayed/out-of-order arrivals.
        for row in db.scalars(stmt.order_by(HydrometerReading.created_at, HydrometerReading.id)).all():
            observed = _aware_utc(row.observed_at)
            interval_start = _aware_utc(row.interval_start_at)
            link, link_status = resolve_link(normalized_links, interval_start, observed)
            resolved_id = link.outorga_id if link else None
            if resolved_id != outorga_id and meter.outorga_id != outorga_id:
                continue
            result.append(SimpleNamespace(id=row.id, external_id=row.external_id,
                observed_at=observed, interval_start_at=interval_start, created_at=_aware_utc(row.created_at),
                volume_m3=row.volume_m3, flow_m3_h=row.flow_m3_h, hydrometer_id=meter.id, unit=row.unit,
                outorga_link_id=link.id if link else None,
                resolved_outorga_id=resolved_id,
                outorga_link_status="confirmado" if link else link_status,
                source="simulada" if meter.is_demo else row.source,
                quality="synthetic_demo" if meter.is_demo else row.quality))
    return result


@app.get("/outorgas/{outorga_id}/usage/annual")
def annual_outorga_usage(outorga_id: int, db: Db, user: CurrentUser, year: int = Query(ge=2000, le=2100)):
    outorga = ensure_outorga(db, outorga_id, user)
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    if year > today.year:
        raise HTTPException(status_code=422, detail="O ano solicitado ainda não ocorreu")
    start = datetime(year, 1, 1, tzinfo=ZoneInfo("America/Sao_Paulo")).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=ZoneInfo("America/Sao_Paulo")).astimezone(timezone.utc)
    if year == today.year:
        end = min(end, datetime.now(timezone.utc))
    readings = readings_for_outorga_period(db, outorga.property_id, outorga.id, start, end)
    demands = {demand.month: demand for demand in outorga.demands}
    months = []
    for month in range(1, 13):
        demand = demands.get(month)
        if not demand:
            months.append({"month": month, "measured_volume_m3": None, "monthly_reference_limit_m3": None, "status": "limite não cadastrado", "coverage": "incompleto"})
            continue
        comparison = compare_month(outorga, demand, readings, year, month)
        months.append({key: comparison[key] for key in ("month", "measured_volume_m3", "daily_assigned_volume_m3", "unassigned_cross_day_volume_m3", "unassigned_cross_day_interval_count", "reconciliation_difference_m3", "monthly_reference_limit_m3", "daily_reference_limit_m3", "operating_days_used", "operating_days_authorized", "authorized_operating_days_exceeded", "authorized_days_schedule_known", "status", "coverage", "period_start_date", "period_end_date", "days_with_reading", "expected_reading_days", "missing_days", "pending_readings")})
    return {"outorga_id": outorga.id, "year": year, "months": months, "coverage": "incompleto", "unit": "m³"}


@app.get("/hydrometers/{hydrometer_id}/readings", response_model=list[HydrometerReadingOut])
def list_hydrometer_readings(hydrometer_id: int, db: Db, user: CurrentUser, skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), start: datetime | None = None, end: datetime | None = None):
    meter = db.get(Hydrometer, hydrometer_id)
    if not meter: raise HTTPException(status_code=404, detail="Hidrômetro não encontrado")
    ensure_reservoir(db, meter.reservoir_id, user)
    stmt = filter_reading_period(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id), HydrometerReading.observed_at, start, end)
    return db.scalars(stmt.order_by(HydrometerReading.observed_at.desc(), HydrometerReading.id.desc()).offset(skip).limit(limit)).all()


@app.get("/hydrometers/{hydrometer_id}/totalizer-audit")
def audit_totalizer(hydrometer_id: int, db: Db, user: CurrentUser):
    meter = db.get(Hydrometer, hydrometer_id)
    if not meter:
        raise HTTPException(status_code=404, detail="Hidrômetro não encontrado")
    ensure_reservoir(db, meter.reservoir_id, user)
    readings = db.scalars(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id, HydrometerReading.raw_totalizer_m3.is_not(None)).order_by(HydrometerReading.observed_at, HydrometerReading.id)).all()
    issues = []
    previous = None
    for reading in readings:
        reason = None
        if previous is None and reading.volume_m3 is not None:
            reason = "Primeiro totalizador possui volume de intervalo sem linha de base registrada"
        elif previous is not None:
            delta = reading.raw_totalizer_m3 - previous.raw_totalizer_m3
            if delta < 0:
                reason = "Totalizador diminuiu: possível reinício, troca ou retorno; requer revisão"
            elif reading.volume_m3 is not None and reading.volume_m3 != delta:
                reason = "Volume registrado difere da diferença entre totalizadores consecutivos"
        if reason:
            issues.append({"reading_id": reading.id, "observed_at": reading.observed_at, "reason": reason, "recorded_volume_m3": reading.volume_m3, "raw_totalizer_m3": reading.raw_totalizer_m3})
        previous = reading
    return {"hydrometer_id": meter.id, "totalizer_readings_checked": len(readings), "issues": issues, "note": "Auditoria indicativa; os registros não foram alterados e não substitui a revisão da sequência e dos vínculos."}


@app.post("/hydrometers/{hydrometer_id}/readings", status_code=201, response_model=HydrometerReadingOut)
def create_hydrometer_reading(hydrometer_id: int, data: HydrometerReadingIn, db: Db, user: CurrentUser, response: Response):
    meter = db.get(Hydrometer, hydrometer_id)
    if not meter: raise HTTPException(status_code=404, detail="Hidrômetro não encontrado")
    ensure_reservoir(db, meter.reservoir_id, user)
    if not meter.is_active:
        raise HTTPException(status_code=409, detail="Hidrômetro inativo não aceita novas leituras")
    if data.external_id:
        old = db.scalar(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id, HydrometerReading.external_id == data.external_id))
        if old:
            old_time = _aware_utc(old.observed_at)
            old_start = _aware_utc(old.interval_start_at)
            new_start = _aware_utc(data.interval_start_at)
            if old_time != data.observed_at.astimezone(timezone.utc) or old_start != new_start or old.raw_totalizer_m3 != data.raw_totalizer_m3 or (data.volume_m3 is not None and old.volume_m3 != data.volume_m3) or old.flow_m3_h != data.flow_m3_h or old.source != data.source:
                raise HTTPException(status_code=409, detail="Identificador externo já usado por leitura diferente")
            response.status_code = 200
            return old
    old_at = db.scalar(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id, HydrometerReading.observed_at == data.observed_at))
    if old_at:
        old_start = _aware_utc(old_at.interval_start_at)
        new_start = _aware_utc(data.interval_start_at)
        if old_start == new_start and (data.volume_m3 is None or old_at.volume_m3 == data.volume_m3) and old_at.raw_totalizer_m3 == data.raw_totalizer_m3 and old_at.flow_m3_h == data.flow_m3_h and old_at.source == data.source:
            response.status_code = 200
            return old_at
        raise HTTPException(status_code=409, detail="Já existe uma leitura deste hidrômetro nesse instante observado")
    volume = data.volume_m3
    quality = data.quality
    interval_start = data.interval_start_at.astimezone(timezone.utc) if data.interval_start_at else None
    if data.raw_totalizer_m3 is not None:
        later = db.scalar(select(HydrometerReading.id).where(HydrometerReading.hydrometer_id == meter.id, HydrometerReading.raw_totalizer_m3.is_not(None), HydrometerReading.observed_at > data.observed_at).limit(1))
        if later:
            raise HTTPException(status_code=409, detail="Leitura histórica de totalizador exige revisão das leituras posteriores")
        previous = db.scalar(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id, HydrometerReading.raw_totalizer_m3.is_not(None), HydrometerReading.observed_at < data.observed_at).order_by(HydrometerReading.observed_at.desc()).limit(1))
        if previous is None:
            volume = None; interval_start = None; quality = "pendente: linha de base do totalizador; volume do intervalo indisponível"
        else:
            delta = data.raw_totalizer_m3 - previous.raw_totalizer_m3
            if delta < 0:
                volume = None; interval_start = None; quality = "inconsistente: totalizador reiniciado ou equipamento trocado; conferir manualmente"
            elif previous.quality.startswith(("inconsistente", "pendente: totalizador anterior")):
                volume = None; interval_start = None; quality = "pendente: totalizador anterior exige revisão; intervalo indisponível"
            else:
                volume = delta
                interval_start = _aware_utc(previous.observed_at)
    if data.raw_totalizer_m3 is None and interval_start is None and volume is not None:
        quality = "pendente: início do intervalo não informado; sem atribuição temporal"
    if meter.kind == "entrada" and not quality.startswith(("inconsistente", "pendente")):
        persisted_links = db.scalars(select(HydrometerOutorgaLink).where(HydrometerOutorgaLink.hydrometer_id == meter.id)).all()
        links = [SimpleNamespace(id=link.id, outorga_id=link.outorga_id,
                    valid_from_at=_aware_utc(link.valid_from_at),
                    valid_until_at=_aware_utc(link.valid_until_at)) for link in persisted_links]
        link, link_status = resolve_link(links, interval_start, data.observed_at.astimezone(timezone.utc))
        if link is None:
            quality = f"pendente: vínculo histórico não confirmado ({link_status})"
    reading = HydrometerReading(hydrometer_id=meter.id, flow_m3_h=data.flow_m3_h, volume_m3=volume,
                                interval_start_at=interval_start, observed_at=data.observed_at.astimezone(timezone.utc),
                                source=data.source, external_id=data.external_id, quality=quality, raw_totalizer_m3=data.raw_totalizer_m3)
    db.add(reading)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Leitura duplicada")
    db.refresh(reading); return reading


@app.get("/level-stations", response_model=list[LevelStationOut])
def list_stations(db: Db, user: CurrentUser, property_id: int | None = None, skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
    stmt = select(LevelStation).join(Reservoir).join(Property).order_by(LevelStation.id)
    if user.role != "admin": stmt = stmt.where(Property.owner_id == user.id)
    if property_id is not None:
        ensure_property(db, property_id, user); stmt = stmt.where(Property.id == property_id)
    return db.scalars(stmt.offset(skip).limit(limit)).all()


@app.post("/level-stations", status_code=201, response_model=LevelStationOut)
def create_station(data: LevelStationIn, db: Db, user: CurrentUser):
    reservoir = ensure_reservoir(db, data.reservoir_id, user)
    if data.maximum_m > reservoir.height_m:
        raise HTTPException(status_code=422, detail="Faixa do sensor excede a altura do reservatório")
    station = LevelStation(**data.model_dump()); db.add(station)
    try: db.commit()
    except IntegrityError:
        db.rollback(); raise HTTPException(status_code=409, detail="Reservatório já possui uma estação de nível")
    db.refresh(station); return station


def station_has_history(db: Session, station_id: int) -> bool:
    return bool(db.scalar(select(LevelReading.id).where(LevelReading.station_id == station_id).limit(1)) or
                db.scalar(select(LevelImageReview.id).where(LevelImageReview.station_id == station_id).limit(1)) or
                db.scalar(select(NormalizedTelemetry.id).where(NormalizedTelemetry.component_type == "level_station", NormalizedTelemetry.component_id == station_id).limit(1)))


def lock_station_for_write(db: Session, station_id: int, user: User) -> LevelStation:
    ensure_level_station(db, station_id, user)
    station = db.scalar(select(LevelStation).where(LevelStation.id == station_id).with_for_update().execution_options(populate_existing=True))
    if not station:
        raise HTTPException(status_code=404, detail="Estação não encontrada")
    return station


@app.patch("/level-stations/{station_id}", response_model=LevelStationOut)
def update_station(station_id: int, data: LevelStationUpdate, db: Db, user: CurrentUser):
    station = lock_station_for_write(db, station_id, user)
    reservoir = ensure_reservoir(db, station.reservoir_id, user)
    if data.maximum_m > reservoir.height_m:
        raise HTTPException(status_code=422, detail="Faixa do sensor excede a altura do reservatório")
    if (data.minimum_m != station.minimum_m or data.maximum_m != station.maximum_m) and station_has_history(db, station.id):
        raise HTTPException(status_code=409, detail="A faixa não pode ser alterada porque a estação possui leituras ou imagens registradas.")
    station.name = data.name
    station.minimum_m = data.minimum_m
    station.maximum_m = data.maximum_m
    db.commit(); db.refresh(station)
    return station


@app.delete("/level-stations/{station_id}", status_code=204)
def delete_station(station_id: int, db: Db, user: CurrentUser):
    station = lock_station_for_write(db, station_id, user)
    if station_has_history(db, station.id):
        raise HTTPException(status_code=409, detail="Esta estação possui leituras ou imagens e não pode ser excluída para preservar o histórico.")
    db.delete(station); db.commit()
    return Response(status_code=204)


@app.get("/level-stations/{station_id}/readings", response_model=list[LevelReadingOut])
def list_level_readings(station_id: int, db: Db, user: CurrentUser, skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), start: datetime | None = None, end: datetime | None = None):
    station = db.get(LevelStation, station_id)
    if not station: raise HTTPException(status_code=404, detail="Estação não encontrada")
    ensure_reservoir(db, station.reservoir_id, user)
    stmt = filter_reading_period(select(LevelReading).where(LevelReading.station_id == station.id), LevelReading.observed_at, start, end)
    return db.scalars(stmt.order_by(LevelReading.observed_at.desc(), LevelReading.id.desc()).offset(skip).limit(limit)).all()


@app.post("/level-stations/{station_id}/readings", status_code=201, response_model=LevelReadingOut)
def create_level_reading(station_id: int, data: LevelReadingIn, db: Db, user: CurrentUser):
    station = lock_station_for_write(db, station_id, user)
    reservoir = ensure_reservoir(db, station.reservoir_id, user)
    values = data.model_dump()
    values["observed_at"] = data.observed_at.astimezone(timezone.utc)
    if data.level_m < station.minimum_m or data.level_m > min(station.maximum_m, reservoir.height_m):
        values["quality"] = "inconsistente: nível fora da faixa do sensor/reservatório; requer revisão"
    reading = LevelReading(station_id=station.id, **values); db.add(reading); db.commit(); db.refresh(reading); return reading


def level_image_review_values(review: LevelImageReview) -> dict:
    return {
        "status": review.status,
        "suggested_level_m": str(review.suggested_level_m) if review.suggested_level_m is not None else None,
        "confirmed_level_m": str(review.confirmed_level_m) if review.confirmed_level_m is not None else None,
        "method": review.method,
        "inconclusive_reason": review.inconclusive_reason,
        "calibration": review.calibration,
    }


def retired_image_reading():
    raise HTTPException(status_code=410, detail="Leitura assistida por imagem descontinuada. Registre o nível diretamente.")


@app.post("/level-stations/{station_id}/image-reviews", status_code=201, response_model=LevelImageReviewOut, dependencies=[Depends(retired_image_reading)])
def upload_level_image(
    station_id: int,
    db: Db,
    user: CurrentUser,
    file: UploadFile = File(...),
    captured_at: datetime = Form(...),
):
    station = ensure_level_station(db, station_id, user)
    reservoir = ensure_reservoir(db, station.reservoir_id, user)
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="Informe data e hora de captura com fuso horÃ¡rio.")
    payload = file.file.read(settings.ruler_image_max_bytes + 1)
    try:
        analysis = validate_and_analyze_image(
            payload,
            file.content_type,
            max_bytes=settings.ruler_image_max_bytes,
            max_pixels=settings.ruler_image_max_pixels,
        )
    except RulerImageError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    root = private_media_root()
    stored_path = None
    try:
        storage_key = persist_original(payload, root, analysis.image_format)
        stored_path = resolve_private_image(root, storage_key)
        review = LevelImageReview(
            property_id=reservoir.property_id,
            station_id=station.id,
            uploaded_by_id=user.id,
            storage_key=storage_key,
            original_name=sanitize_original_filename(file.filename),
            content_type=analysis.content_type,
            size_bytes=len(payload),
            width_px=analysis.width,
            height_px=analysis.height,
            captured_at=captured_at.astimezone(timezone.utc),
            status="inconclusive",
            method=analysis.method,
            inconclusive_reason=analysis.reason,
            analysis_details=analysis.analysis_details,
        )
        db.add(review)
        db.flush()
        append_level_image_revision(db, review, user, "uploaded", {}, {
            "status": review.status,
            "captured_at": captured_at.isoformat(),
            "unit": review.unit,
            "method": review.method,
            "inconclusive_reason": review.inconclusive_reason,
            "original_name": review.original_name,
        })
        db.commit()
        db.refresh(review)
        return review
    except Exception:
        db.rollback()
        if stored_path is not None:
            stored_path.unlink(missing_ok=True)
        raise


@app.get("/level-stations/{station_id}/image-reviews", response_model=list[LevelImageReviewOut])
def list_level_image_reviews(station_id: int, db: Db, user: CurrentUser, skip: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    station = ensure_level_station(db, station_id, user)
    return db.scalars(select(LevelImageReview).where(LevelImageReview.station_id == station.id).order_by(LevelImageReview.captured_at.desc()).offset(skip).limit(limit)).all()


@app.get("/level-image-reviews/{review_id}", response_model=LevelImageReviewOut)
def get_level_image_review(review_id: int, db: Db, user: CurrentUser):
    return ensure_level_image_review(db, review_id, user)


@app.get("/level-image-reviews/{review_id}/image")
def get_level_image(review_id: int, db: Db, user: CurrentUser):
    review = ensure_level_image_review(db, review_id, user)
    try:
        path = resolve_private_image(private_media_root(), review.storage_key)
    except RulerImageError:
        raise HTTPException(status_code=404, detail="Imagem nÃ£o encontrada")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Imagem nÃ£o encontrada")
    return FileResponse(path, media_type=review.content_type, filename=review.original_name, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@app.post("/level-image-reviews/{review_id}/suggestion", response_model=LevelImageReviewOut, dependencies=[Depends(retired_image_reading)])
def suggest_level_image_value(review_id: int, data: LevelImageSuggestionIn, db: Db, user: CurrentUser):
    review = ensure_level_image_review(db, review_id, user)
    station = ensure_level_station(db, review.station_id, user)
    reservoir = ensure_reservoir(db, station.reservoir_id, user)
    if data.level_m < station.minimum_m or data.level_m > min(station.maximum_m, reservoir.height_m):
        raise HTTPException(status_code=422, detail="NÃ­vel informado fora da faixa fÃ­sica da estaÃ§Ã£o/reservatÃ³rio.")
    previous = level_image_review_values(review)
    mark_image_review_pending(review, db)
    review.suggested_level_m = data.level_m
    review.method = "manual_entry"
    review.inconclusive_reason = None
    review.calibration = None
    append_level_image_revision(db, review, user, "manual_suggestion", previous, level_image_review_values(review))
    db.commit(); db.refresh(review)
    return review


@app.post("/level-image-reviews/{review_id}/calibrate", response_model=LevelImageReviewOut, dependencies=[Depends(retired_image_reading)])
def calibrate_level_image(review_id: int, data: RulerCalibrationIn, db: Db, user: CurrentUser):
    review = ensure_level_image_review(db, review_id, user)
    station = ensure_level_station(db, review.station_id, user)
    reservoir = ensure_reservoir(db, station.reservoir_id, user)
    try:
        result = calibrated_level(
            width=review.width_px,
            height=review.height_px,
            reference_1=data.reference_1.model_dump(),
            reference_2=data.reference_2.model_dump(),
            waterline=data.waterline.model_dump(),
            minimum_m=station.minimum_m,
            maximum_m=min(station.maximum_m, reservoir.height_m),
        )
    except RulerImageError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    previous = level_image_review_values(review)
    calibration = {
        "reference_1": {key: str(value) for key, value in data.reference_1.model_dump().items()},
        "reference_2": {key: str(value) for key, value in data.reference_2.model_dump().items()},
        "waterline": {key: str(value) for key, value in data.waterline.model_dump().items()},
        "interpolation": "linear_y_between_two_reviewer-selected_marks_on_this_image",
    }
    mark_image_review_pending(review, db)
    review.suggested_level_m = result
    review.method = "reviewer_selected_individual_calibration"
    review.inconclusive_reason = None
    review.calibration = calibration
    append_level_image_revision(db, review, user, "image_calibrated", previous, level_image_review_values(review))
    db.commit(); db.refresh(review)
    return review


@app.post("/level-image-reviews/{review_id}/confirm", response_model=LevelImageConfirmationOut, dependencies=[Depends(retired_image_reading)])
def confirm_level_image(review_id: int, data: LevelImageSuggestionIn, db: Db, user: CurrentUser):
    review = ensure_level_image_review(db, review_id, user)
    if review.status != "pending_review":
        raise HTTPException(status_code=409, detail="Registre uma sugestÃ£o calibrada ou manual antes de confirmar a leitura.")
    station = ensure_level_station(db, review.station_id, user)
    reservoir = ensure_reservoir(db, station.reservoir_id, user)
    if data.level_m < station.minimum_m or data.level_m > min(station.maximum_m, reservoir.height_m):
        raise HTTPException(status_code=422, detail="NÃ­vel confirmado fora da faixa fÃ­sica da estaÃ§Ã£o/reservatÃ³rio.")
    previous = level_image_review_values(review)
    old_reading = db.scalar(select(LevelReading).where(LevelReading.image_review_id == review.id))
    if old_reading is None:
        reading = LevelReading(
            station_id=station.id,
            level_m=data.level_m,
            observed_at=review.captured_at,
            source="imagem_revisada",
            quality="revisada por usuÃ¡rio; evidÃªncia fotogrÃ¡fica associada",
            image_review_id=review.id,
        )
        db.add(reading)
    else:
        reading = old_reading
        reading.level_m = data.level_m
        reading.observed_at = review.captured_at
        reading.source = "imagem_revisada"
        reading.quality = "revisada por usuÃ¡rio; evidÃªncia fotogrÃ¡fica associada"
    review.status = "confirmed"
    review.confirmed_level_m = data.level_m
    review.reviewed_by_id = user.id
    review.reviewed_at = datetime.now(timezone.utc)
    corrected = level_image_review_values(review)
    corrected["reading_level_m"] = str(data.level_m)
    append_level_image_revision(db, review, user, "confirmed_or_corrected", previous, corrected)
    db.commit(); db.refresh(review); db.refresh(reading)
    return {"review": review, "reading": reading}


@app.get("/level-image-reviews/{review_id}/history", response_model=list[LevelImageReviewRevisionOut])
def level_image_review_history(review_id: int, db: Db, user: CurrentUser):
    review = ensure_level_image_review(db, review_id, user)
    return db.scalars(select(LevelImageReviewRevision).where(LevelImageReviewRevision.review_id == review.id).order_by(LevelImageReviewRevision.created_at, LevelImageReviewRevision.id)).all()


def _load_cemig_catalog():
    try:
        if fetch_cemig_application_rows is not _default_fetch_cemig_application_rows:
            return fetch_cemig_application_rows()
        return scrape_cemig_b2_rural_tariffs()
    except (AneelTariffError, httpx.HTTPError) as exc:
        detail = str(exc) if isinstance(exc, AneelTariffError) else "Fonte oficial de tarifas da CEMIG indisponível no momento. Tente novamente mais tarde."
        raise HTTPException(status_code=503, detail=detail) from exc


def _load_cemig_catalog_safe() -> tuple[dict | None, str | None]:
    try:
        if fetch_cemig_application_rows is not _default_fetch_cemig_application_rows:
            return fetch_cemig_application_rows(), None
        return scrape_cemig_b2_rural_tariffs(), None
    except (AneelTariffError, httpx.HTTPError) as exc:
        detail = str(exc) if isinstance(exc, AneelTariffError) else "Fonte oficial de tarifas da CEMIG indisponível no momento."
        return None, detail


def _catalog_row_importable(row: dict) -> bool:
    return row.get("import_allowed") is not False and bool(row.get("valid_from")) and row.get("value_brl_kwh") is not None


@app.get("/energy/tariffs/aneel/cemig/catalog/{property_id}")
def list_aneel_cemig_tariff_catalog(property_id: int, db: Db, user: CurrentUser):
    """Consulta ao vivo as tarifas vigentes da CEMIG sem armazenar dados voláteis no banco."""
    ensure_property(db, property_id, user)
    return _load_cemig_catalog()


@app.post("/energy/tariffs/aneel/cemig/sync/{property_id}")
def sync_aneel_cemig_tariffs(property_id: int, db: Db, user: CurrentUser):
    """Executa o web scraping das tarifas vigentes da CEMIG em tempo real (sem persistência em BD)."""
    ensure_property(db, property_id, user)
    catalog = _load_cemig_catalog()
    importable = [row for row in catalog["records"] if _catalog_row_importable(row)]
    if not importable:
        raise HTTPException(status_code=409, detail="A fonte respondeu, mas nenhuma tarifa tem unidade e vigência confirmadas.")
    return {
        "source": catalog.get("source"),
        "source_reference": catalog.get("source_reference"),
        "fetched_at": catalog.get("fetched_at"),
        "flags": catalog.get("flags", {}),
        "records": catalog["records"],
        "tariffs": importable,
    }


@app.get("/energy/tariffs/{property_id}")
def list_tariffs(property_id: int, db: Db, user: CurrentUser):
    """Retorna as tarifas vigentes consultadas em tempo de execução (sem leitura/gravação em BD)."""
    prop = ensure_property(db, property_id, user)
    if is_demo_property(settings, user, prop):
        return []
    catalog, _ = _load_cemig_catalog_safe()
    if not catalog:
        return []
    return [row for row in catalog.get("records", []) if _catalog_row_importable(row)]


@app.get("/energy/estimate/{property_id}")
def estimate_energy(property_id: int, db: Db, user: CurrentUser, start: date | None = None, end: date | None = None):
    prop = ensure_property(db, property_id, user)
    demo_property = is_demo_property(settings, user, prop)
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date(); start = start or today.replace(day=1); end = end or today
    if end < start: raise HTTPException(status_code=422, detail="Intervalo inválido")
    period_start = datetime.combine(start, time.min, ZoneInfo("America/Sao_Paulo")).astimezone(timezone.utc)
    period_end = datetime.combine(end + timedelta(days=1), time.min, ZoneInfo("America/Sao_Paulo")).astimezone(timezone.utc)
    meters = list(db.scalars(select(Hydrometer).join(Reservoir).where(
        Reservoir.property_id == property_id, Hydrometer.is_active.is_(True),
        or_(Hydrometer.kind == "entrada", Hydrometer.rated_power_kw.is_not(None), Hydrometer.rated_power_cv.is_not(None)),
    ).order_by(Hydrometer.id)))
    readings = {}
    for meter in meters:
        rows = db.scalars(select(HydrometerReading).where(
            HydrometerReading.hydrometer_id == meter.id,
            or_(and_(HydrometerReading.interval_start_at.is_not(None), HydrometerReading.interval_start_at < period_end, HydrometerReading.observed_at > period_start),
                and_(HydrometerReading.interval_start_at.is_(None), HydrometerReading.observed_at >= period_start, HydrometerReading.observed_at < period_end)),
        ).order_by(HydrometerReading.observed_at, HydrometerReading.id)).all()
        readings[meter.id] = [
            SimpleNamespace(volume_m3=row.volume_m3, flow_m3_h=row.flow_m3_h, quality=row.quality, source=row.source,
                            unit=row.unit, interval_start_at=_aware_utc(row.interval_start_at), observed_at=_aware_utc(row.observed_at))
            for row in rows
        ]

    live_tariffs: list[dict] = []
    by_flag: dict[str, dict] = {}
    tariff_error: str | None = None
    if not demo_property:
        catalog, tariff_error = _load_cemig_catalog_safe()
        if catalog:
            for row in catalog.get("records", []):
                if not _catalog_row_importable(row):
                    continue
                live_tariffs.append(row)
                key = row.get("flag_key") or tariff_flag_key(row.get("modality")) or "verde"
                by_flag.setdefault(key, row)

    base_row = by_flag.get("verde") or (live_tariffs[0] if live_tariffs else None)
    base_rate = Decimal(str(base_row["value_brl_kwh"])) if base_row else None
    result = energy_estimate(meters, {m.id: readings[m.id] for m in meters}, base_rate, period_start, period_end)
    energy_kwh = result["energy_kwh"]
    result["flag_costs"] = {
        key: {
            "modality": row["modality"],
            "rate_brl_kwh": Decimal(str(row["value_brl_kwh"])),
            "valid_from": row.get("valid_from"),
            "valid_until": row.get("valid_until"),
            "cost_brl": energy_kwh * Decimal(str(row["value_brl_kwh"])) if energy_kwh is not None else None,
        }
        for key, row in by_flag.items()
    }
    result.update({
        "property_id": property_id,
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "tariff": base_row,
        "live_tariffs": live_tariffs,
        "tariff_error": tariff_error,
        "is_demo": demo_property,
    })
    return result


def _demo_monthly_weather_payload(prop: Property) -> dict:
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    start = today.replace(day=1)
    days = []
    cursor = start
    idx = 0
    while cursor <= today:
        days.append({
            "data": cursor.isoformat(),
            "temp_media_c": round(24.2 + (idx % 4) * 0.7, 1),
            "chuva_mm": round(8.4 if idx % 5 == 2 else 0.0, 1),
            "umidade_media_pct": round(66.0 + (idx % 5) * 2.5, 1),
            "ponto_orvalho_medio_c": round(17.1 + (idx % 3) * 0.6, 1),
            "vento_medio_kmh": round(9.8 + (idx % 4) * 1.1, 1),
            "pressao_media_hpa": round(1013.2 + (idx % 3) * 0.8, 1),
            "radiacao_solar_mj_m2": round(18.6 + (idx % 4) * 1.2, 2),
        })
        cursor += timedelta(days=1)
        idx += 1
    return {
        "municipio_solicitado": prop.city,
        "uf": prop.state,
        "localidade_referencia": f"{prop.city} - {prop.state} (simulação)",
        "url_fonte": None,
        "coletado_em": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        "altitude_m": 890.0,
        "coordenadas": {"latitude": float(prop.latitude or -18.72), "longitude": float(prop.longitude or -47.49)},
        "resumo_periodo": {
            "data_inicio": start.isoformat(),
            "data_fim": today.isoformat(),
            "dias_analisados": len(days),
            "temp_media_c": round(sum(d["temp_media_c"] for d in days) / max(len(days), 1), 1),
            "chuva_acumulada_mm": round(sum(d["chuva_mm"] for d in days), 1),
            "umidade_media_pct": round(sum(d["umidade_media_pct"] for d in days) / max(len(days), 1), 1),
            "ponto_orvalho_medio_c": round(sum(d["ponto_orvalho_medio_c"] for d in days) / max(len(days), 1), 1),
            "vento_medio_kmh": round(sum(d["vento_medio_kmh"] for d in days) / max(len(days), 1), 1),
            "pressao_media_hpa": round(sum(d["pressao_media_hpa"] for d in days) / max(len(days), 1), 1),
            "radiacao_solar_media_mj_m2": round(sum(d["radiacao_solar_mj_m2"] for d in days) / max(len(days), 1), 2),
        },
        "relatorio_diario": days,
    }


def _load_property_evaporation_inputs(db: Session, property_id: int):
    reservoirs = list(db.scalars(select(Reservoir).where(Reservoir.property_id == property_id).order_by(Reservoir.id)))
    level_readings_by_reservoir: dict[int, list] = {}
    for res in reservoirs:
        station = db.scalar(select(LevelStation).where(LevelStation.reservoir_id == res.id))
        if station:
            level_readings_by_reservoir[res.id] = list(
                db.scalars(select(LevelReading).where(LevelReading.station_id == station.id).order_by(LevelReading.observed_at, LevelReading.id))
            )
        else:
            level_readings_by_reservoir[res.id] = []

    hydrometers = list(
        db.scalars(select(Hydrometer).join(Reservoir).where(Reservoir.property_id == property_id).order_by(Hydrometer.id))
    )
    hydrometer_readings_by_meter: dict[int, list] = {}
    for meter in hydrometers:
        hydrometer_readings_by_meter[meter.id] = list(
            db.scalars(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id).order_by(HydrometerReading.observed_at, HydrometerReading.id))
        )
    return reservoirs, level_readings_by_reservoir, hydrometers, hydrometer_readings_by_meter


@app.post("/properties/{property_id}/meteorology/live-jobs")
def start_live_meteorology_job(property_id: int, db: Db, user: CurrentUser):
    """Inicia o web scraping ao vivo da meteorologia do mês atual (sem gravação no banco)."""
    prop = ensure_property(db, property_id, user)
    if is_demo_property(settings, user, prop):
        return {"status": "ready", "is_demo": True, "weather": _demo_monthly_weather_payload(prop)}
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    start = today.replace(day=1)
    return live_meteorology_jobs.start_job(
        property_id=property_id,
        scope=f"month:{today.year}-{today.month:02d}",
        city=prop.city,
        state=prop.state,
        start_date=start.isoformat(),
        end_date=today.isoformat(),
        fallback_latitude=float(prop.latitude) if prop.latitude is not None else None,
    )


@app.get("/properties/{property_id}/meteorology/live-jobs/{job_id}")
def poll_live_meteorology_job(property_id: int, job_id: str, db: Db, user: CurrentUser):
    ensure_property(db, property_id, user)
    job = live_meteorology_jobs.get_job(property_id, job_id, consume=False)
    if job is None:
        raise HTTPException(status_code=404, detail="Execução de coleta não encontrada ou expirada.")
    if job["status"] == "failed":
        return {"status": "failed", "job_id": job_id, "error": job["error"], "progress": job["progress"]}
    if job["status"] != "ready":
        return {"status": "scraping", "job_id": job_id, "progress": job["progress"], "elapsed_seconds": job["elapsed_seconds"]}
    return {"status": "ready", "is_demo": False, "weather": job["result"], "elapsed_seconds": job["elapsed_seconds"]}


@app.post("/properties/{property_id}/evaporation/live-jobs")
def start_live_evaporation_job(property_id: int, db: Db, user: CurrentUser):
    """Inicia o web scraping ao vivo da meteorologia de 01/01 até hoje para cálculo de evaporação."""
    prop = ensure_property(db, property_id, user)
    if is_demo_property(settings, user, prop):
        reservoirs, level_by_res, meters, readings_by_meter = _load_property_evaporation_inputs(db, property_id)
        demo_weather_data = _demo_monthly_weather_payload(prop)
        dashboard_data = build_evaporation_dashboard(
            property_obj=prop,
            reservoirs=reservoirs,
            level_readings_by_reservoir=level_by_res,
            hydrometers=meters,
            hydrometer_readings_by_meter=readings_by_meter,
            weather_data=demo_weather_data,
        )
        return {"status": "ready", "is_demo": True, "dashboard": dashboard_data}
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    start = date(today.year, 1, 1)
    return live_meteorology_jobs.start_job(
        property_id=property_id,
        scope=f"year:{today.year}",
        city=prop.city,
        state=prop.state,
        start_date=start.isoformat(),
        end_date=today.isoformat(),
        fallback_latitude=float(prop.latitude) if prop.latitude is not None else None,
    )


@app.get("/properties/{property_id}/evaporation/live-jobs/{job_id}")
def poll_live_evaporation_job(property_id: int, job_id: str, db: Db, user: CurrentUser, reservoir_id: int | None = None):
    prop = ensure_property(db, property_id, user)
    job = live_meteorology_jobs.get_job(property_id, job_id, consume=False)
    if job is None:
        raise HTTPException(status_code=404, detail="Execução de coleta não encontrada ou expirada.")
    if job["status"] == "failed":
        return {"status": "failed", "job_id": job_id, "error": job["error"], "progress": job["progress"]}
    if job["status"] != "ready":
        return {"status": "scraping", "job_id": job_id, "progress": job["progress"], "elapsed_seconds": job["elapsed_seconds"]}
    reservoirs, level_by_res, meters, readings_by_meter = _load_property_evaporation_inputs(db, property_id)
    dashboard_data = build_evaporation_dashboard(
        property_obj=prop,
        reservoirs=reservoirs,
        level_readings_by_reservoir=level_by_res,
        hydrometers=meters,
        hydrometer_readings_by_meter=readings_by_meter,
        weather_data=job["result"],
        selected_reservoir_id=reservoir_id,
    )
    return {"status": "ready", "is_demo": False, "dashboard": dashboard_data, "elapsed_seconds": job["elapsed_seconds"]}


@app.get("/evaporation/estimate/{property_id}")
def estimate_evaporation(property_id: int, db: Db, user: CurrentUser):
    prop = ensure_property(db, property_id, user)
    if is_demo_property(settings, user, prop):
        reservoir = db.scalar(select(Reservoir).where(Reservoir.property_id == property_id).order_by(Reservoir.id))
        if reservoir:
            return demo_balance(reservoir.id)
    result = water_balance(area_m2=None, duration_days=None, rain_mm=None, inflow_m3=None, outflow_m3=None, other_outflow_m3=None, initial_volume_m3=None, final_volume_m3=None)
    result["history"] = _integration_routes.monthly_history(property_id, db, user, datetime.now(ZoneInfo("America/Sao_Paulo")).year)["history"]
    return result


@app.get("/dashboard/{property_id}")
def dashboard(property_id: int, db: Db, user: CurrentUser):
    prop = ensure_property(db, property_id, user)
    reservoirs = list(db.scalars(select(Reservoir).options(selectinload(Reservoir.hydrometers), selectinload(Reservoir.level_station)).where(Reservoir.property_id == property_id).order_by(Reservoir.id)))
    permits = list(db.scalars(select(Outorga).options(selectinload(Outorga.demands)).where(Outorga.property_id == property_id).order_by(Outorga.id)))
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    permit_summaries = []
    recent_meters = []
    latest_levels = []
    for permit in permits:
        demand = next((d for d in permit.demands if d.month == today.month), None)
        if demand:
            month_start = datetime.combine(today.replace(day=1), time.min, ZoneInfo("America/Sao_Paulo")).astimezone(timezone.utc)
            month_end = datetime.combine(today + timedelta(days=1), time.min, ZoneInfo("America/Sao_Paulo")).astimezone(timezone.utc)
            readings = readings_for_outorga_period(db, property_id, permit.id, month_start, month_end)
            summary = compare_month(permit, demand, readings, today.year, today.month)
            permit_summaries.append({"outorga_id": permit.id, "name": permit.name, "validity_status": "inativa" if not permit.is_active else ("vigente" if permit.valid_from <= today <= permit.valid_until else "fora da vigência"), **summary})
    for reservoir in reservoirs:
        for meter in reservoir.hydrometers:
            recent = db.scalars(select(HydrometerReading).where(HydrometerReading.hydrometer_id == meter.id).order_by(HydrometerReading.observed_at.desc()).limit(35)).all()
            recent_meters.append({"hydrometer": meter, "readings": recent})
        if reservoir.level_station:
            reading = db.scalar(select(LevelReading).where(LevelReading.station_id == reservoir.level_station.id).order_by(LevelReading.observed_at.desc()).limit(1))
            volume = None
            if reading and not reading.quality.startswith(("inconsistente", "pendente", "inconclusiva")):
                try: volume = reservoir_volume(reservoir.base_width_m, reservoir.base_length_m, reservoir.top_width_m, reservoir.top_length_m, reservoir.height_m, reading.level_m)
                except ValueError: volume = None
            latest_levels.append({"reservoir_id": reservoir.id, "reservoir_name": reservoir.name, "station": reservoir.level_station, "latest": reading, "volume_m3": volume, "volume_status": "calculado pela geometria retangular inclinada" if volume is not None else "indisponível"})
        else:
            latest_levels.append({"reservoir_id": reservoir.id, "reservoir_name": reservoir.name, "station": None, "latest": None, "volume_m3": None, "volume_status": "estação sem cadastro"})
    return {
        "property": {"id": prop.id, "name": prop.name, "cep": prop.cep, "city": prop.city, "state": prop.state, "has_boundary": bool(prop.boundary_kml)},
        "reservoirs": [{"id": r.id, "property_id": r.property_id, "name": r.name, "base_width_m": r.base_width_m, "base_length_m": r.base_length_m, "top_width_m": r.top_width_m, "top_length_m": r.top_length_m, "height_m": r.height_m, "geometry_assumption": r.geometry_assumption} for r in reservoirs],
        "outorgas": [{"id": o.id, "name": o.name, "permit_number": o.permit_number, "valid_from": o.valid_from, "valid_until": o.valid_until, "is_demo": o.is_demo} for o in permits],
        "monthly_comparisons": permit_summaries,
        "latest_levels": [{
            "reservoir_id": item["reservoir_id"], "reservoir_name": item["reservoir_name"],
            "station": None if item["station"] is None else {"id": item["station"].id, "reservoir_id": item["station"].reservoir_id, "name": item["station"].name, "minimum_m": item["station"].minimum_m, "maximum_m": item["station"].maximum_m},
            "latest": None if item["latest"] is None else {"id": item["latest"].id, "station_id": item["latest"].station_id, "level_m": item["latest"].level_m, "observed_at": item["latest"].observed_at, "created_at": item["latest"].created_at, "source": item["latest"].source, "quality": item["latest"].quality},
            "volume_m3": item["volume_m3"], "volume_status": item["volume_status"],
        } for item in latest_levels],
        "recent_hydrometers": [{"hydrometer": {"id": item["hydrometer"].id, "reservoir_id": item["hydrometer"].reservoir_id, "outorga_id": item["hydrometer"].outorga_id, "name": item["hydrometer"].name, "kind": item["hydrometer"].kind, "rated_power_kw": item["hydrometer"].rated_power_kw, "rated_power_cv": item["hydrometer"].rated_power_cv, "is_demo": item["hydrometer"].is_demo}, "readings": [{"id": r.id, "volume_m3": r.volume_m3, "flow_m3_h": r.flow_m3_h, "interval_start_at": r.interval_start_at, "observed_at": r.observed_at, "created_at": r.created_at, "source": r.source, "unit": r.unit, "quality": r.quality} for r in item["readings"]]} for item in recent_meters],
        "evaporation": {"status": "dados insuficientes", "message": "Informe área superficial, precipitação, níveis e fluxos do mesmo intervalo para calcular o balanço."},
        "coverage": "incompleto até haver cobertura diária registrada", "updated_at": datetime.now(timezone.utc),
    }


# Routes need the authorization helpers defined above; registration is deliberately last.
from app import integration_routes as _integration_routes  # noqa: E402,F401
