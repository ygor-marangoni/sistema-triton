export function propertyCoordinates(property) {
  if (property?.latitude == null || property?.longitude == null || property.latitude === '' || property.longitude === '') return null
  const latitude = Number(property.latitude)
  const longitude = Number(property.longitude)
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return null
  if (latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) return null
  return [latitude, longitude]
}

export function filterMapProperties(properties, { query = '', city = '', location = 'all' } = {}) {
  const search = query.trim().toLocaleLowerCase('pt-BR')
  return properties.filter((property) => {
    const located = propertyCoordinates(property) !== null
    if (location === 'located' && !located) return false
    if (location === 'pending' && located) return false
    if (city && property.city !== city) return false
    if (!search) return true
    return `${property.name} ${property.city} ${property.state}`.toLocaleLowerCase('pt-BR').includes(search)
  })
}

export function findMapProperty(properties, id) {
  return properties.find((property) => property.id === Number(id)) || null
}

export function parseReservoirKml(kml) {
  const polygons = []
  const polygonPattern = /<(?:[\w.-]+:)?Polygon\b[^>]*>([\s\S]*?)<\/(?:[\w.-]+:)?Polygon\s*>/gi
  let polygonMatch
  while ((polygonMatch = polygonPattern.exec(kml || '')) !== null) {
    const polygonMarkup = polygonMatch[1]
    const outerPattern = /<(?:[\w.-]+:)?outerBoundaryIs\b[^>]*>([\s\S]*?)<\/(?:[\w.-]+:)?outerBoundaryIs\s*>/i
    const outerMatch = outerPattern.exec(polygonMarkup)
    if (!outerMatch) continue
    const coordinateMatch = /<(?:[\w.-]+:)?coordinates\b[^>]*>([\s\S]*?)<\/(?:[\w.-]+:)?coordinates\s*>/i.exec(outerMatch[1])
    if (!coordinateMatch) continue
    const ring = coordinateMatch[1].trim().split(/\s+/).map((position) => {
      const [longitudeText, latitudeText] = position.split(',')
      const latitude = Number(latitudeText)
      const longitude = Number(longitudeText)
      if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) return null
      return [latitude, longitude]
    })
    if (ring.length >= 3 && ring.every(Boolean)) polygons.push(ring)
  }
  return polygons
}

export function extractKmlVertices(kml) {
  const rings = parseReservoirKml(kml)
  if (!rings.length) return []
  const ring = [...rings[0]]
  if (ring.length >= 4) {
    const first = ring[0]
    const last = ring[ring.length - 1]
    if (Math.abs(first[0] - last[0]) < 1e-9 && Math.abs(first[1] - last[1]) < 1e-9) {
      ring.pop()
    }
  }
  return ring
}

export function buildPolygonKml(points, name = 'Reservatório') {
  const valid = (points || []).filter((pt) => Array.isArray(pt) && pt.length >= 2 && Number.isFinite(Number(pt[0])) && Number.isFinite(Number(pt[1])))
  if (valid.length < 3) return ''
  const closed = [...valid, valid[0]]
  const coords = closed.map(([lat, lng]) => `${Number(lng).toFixed(6)},${Number(lat).toFixed(6)},0`).join(' ')
  const safeName = String(name || 'Reservatório').replace(/[<>&'"]/g, '')
  return `<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>${safeName}</name><Polygon><outerBoundaryIs><LinearRing><coordinates>${coords}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark></Document></kml>`
}

export async function extractKmlFromKmzBuffer(buffer) {
  const bytes = new Uint8Array(buffer)
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  let offset = 0
  const decoder = new TextDecoder('utf-8')
  while (offset + 30 <= bytes.length) {
    const signature = view.getUint32(offset, true)
    if (signature !== 0x04034b50) break
    const compression = view.getUint16(offset + 8, true)
    const compressedSize = view.getUint32(offset + 18, true)
    const fileNameLength = view.getUint16(offset + 26, true)
    const extraLength = view.getUint16(offset + 28, true)
    const nameBytes = bytes.subarray(offset + 30, offset + 30 + fileNameLength)
    const entryName = decoder.decode(nameBytes)
    const dataStart = offset + 30 + fileNameLength + extraLength
    const dataEnd = dataStart + compressedSize
    if (dataEnd > bytes.length) break
    if (entryName.toLowerCase().endsWith('.kml')) {
      const compressedData = bytes.subarray(dataStart, dataEnd)
      if (compression === 0) {
        return decoder.decode(compressedData)
      }
      if (compression === 8 && typeof DecompressionStream !== 'undefined') {
        const ds = new DecompressionStream('deflate-raw')
        const writer = ds.writable.getWriter()
        writer.write(compressedData)
        writer.close()
        const decompressedBuffer = await new Response(ds.readable).arrayBuffer()
        return decoder.decode(new Uint8Array(decompressedBuffer))
      }
      throw new Error('Formato de compressão KMZ não suportado neste navegador.')
    }
    offset = dataEnd
  }
  throw new Error('Nenhum arquivo .kml foi encontrado dentro do pacote .kmz.')
}
