// Bound both sides of gzip before buffering or parsing untrusted uploads.
function byteLimit(maxBytes: number) {
  let bytes = 0
  return new TransformStream<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>({
    transform(chunk, controller) {
      bytes += chunk.byteLength
      if (bytes > maxBytes) throw new Error('Sticker exceeds preview limit')
      controller.enqueue(chunk)
    },
  })
}

interface Layer {
  ty: number
  refId?: string
  shapes?: Shape[]
}

interface Shape {
  ty: string
  it?: Shape[]
}

interface Composition {
  id: string
  layers: Layer[]
}

function checkLayers(layers: Layer[], assets: Composition[]) {
  // Only local vector compositions are allowed. Count every reference to
  // bound nested compositions, including repeated or circular references.
  const compositions = new Map(assets.map(asset => [asset.id, asset.layers]))
  let remaining = 1024
  function checkShape(shape: Shape) {
    if (shape.ty === 'rp') throw new Error('Unsupported shape repeater')
    shape.it?.forEach(checkShape)
  }
  function visit(items: Layer[] | undefined, depth: number) {
    if (!Array.isArray(items) || depth > 16) throw new Error('Invalid sticker composition')
    for (const layer of items) {
      if (--remaining < 0) throw new Error('Too many sticker layers')
      if (layer.ty === 0 && layer.refId) visit(compositions.get(layer.refId), depth + 1)
      else if (layer.ty === 4) layer.shapes?.forEach(checkShape)
      else if (layer.ty !== 3) throw new Error('Unsupported sticker layer')
    }
  }
  visit(layers, 0)
}

export async function readTgs(response: Response) {
  if (!response.ok || !response.body) throw new Error('Sticker unavailable')
  const stream = response.body
    .pipeThrough(byteLimit(256 * 1024))
    .pipeThrough(new DecompressionStream('gzip'))
    .pipeThrough(byteLimit(4 * 1024 * 1024))
  const data = await new Response(stream).json()
  const { w, h, fr, ip, op, layers, assets = [] } = data
  if (![w, h, fr, ip, op].every(Number.isFinite)
      || w <= 0 || w > 1024 || h <= 0 || h > 1024
      || fr <= 0 || fr > 60 || op - ip < 1 || op - ip > 180
      || !Array.isArray(layers) || !layers.length) {
    throw new Error('Invalid sticker dimensions or timeline')
  }
  // Never let the player fetch extra segments, fonts, audio or images.
  if (data.segments || data.fonts || data.chars || !Array.isArray(assets)
      || assets.some(asset => !Array.isArray(asset.layers) || asset.p || asset.u)) {
    throw new Error('Sticker must be self-contained')
  }
  checkLayers(layers, assets)
  return data
}
