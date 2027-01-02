export type UuidV4 = `${string}-${string}-${string}-${string}-${string}`

export interface CryptoUuidSource {
  randomUUID?: () => UuidV4
  getRandomValues?: (array: Uint8Array) => Uint8Array
}

export function formatUuidV4FromBytes(bytes: Uint8Array): UuidV4 {
  if (bytes.length < 16) {
    throw new RangeError('UUID v4 requires at least 16 random bytes.')
  }
  const b6 = (bytes[6]! & 0x0f) | 0x40
  const b8 = (bytes[8]! & 0x3f) | 0x80
  const hex = (value: number) => value.toString(16).padStart(2, '0')
  return `${hex(bytes[0]!)}${hex(bytes[1]!)}${hex(bytes[2]!)}${hex(bytes[3]!)}-${hex(bytes[4]!)}${hex(bytes[5]!)}-${hex(b6)}${hex(bytes[7]!)}-${hex(b8)}${hex(bytes[9]!)}-${hex(bytes[10]!)}${hex(bytes[11]!)}${hex(bytes[12]!)}${hex(bytes[13]!)}${hex(bytes[14]!)}${hex(bytes[15]!)}`
}

export function randomUUID(cryptoObject: CryptoUuidSource | undefined = globalThis.crypto): UuidV4 {
  let nativeRandomUUID: (() => UuidV4) | undefined
  try {
    nativeRandomUUID = cryptoObject?.randomUUID
  } catch {
    nativeRandomUUID = undefined
  }
  if (cryptoObject && typeof nativeRandomUUID === 'function') {
    return nativeRandomUUID.call(cryptoObject)
  }
  if (cryptoObject && typeof cryptoObject.getRandomValues === 'function') {
    const bytes = new Uint8Array(16)
    cryptoObject.getRandomValues(bytes)
    return formatUuidV4FromBytes(bytes)
  }
  throw new Error('Web Crypto getRandomValues is unavailable in this environment.')
}

export function ensureCryptoRandomUUID(
  target: {
    crypto?: CryptoUuidSource
    Crypto?: { readonly prototype?: { randomUUID?: () => UuidV4 } }
  } = globalThis,
): void {
  try {
    const cryptoObject = target.crypto
    if (!cryptoObject || typeof cryptoObject.randomUUID === 'function') {
      return
    }
    const getRandomValues = cryptoObject.getRandomValues
    if (typeof getRandomValues !== 'function') {
      return
    }
    const defaultGetRandomValues = getRandomValues.bind(cryptoObject)
    const fallback = function (this: CryptoUuidSource | void): UuidV4 {
      const bytes = new Uint8Array(16)
      if (this && typeof this.getRandomValues === 'function') {
        this.getRandomValues(bytes)
      } else {
        defaultGetRandomValues(bytes)
      }
      return formatUuidV4FromBytes(bytes)
    }
    try {
      const proto = target.Crypto?.prototype
      if (proto && typeof proto.randomUUID !== 'function') {
        Object.defineProperty(proto, 'randomUUID', {
          value: fallback,
          configurable: true,
          writable: true,
        })
      }
    } catch {
      // Fall through to defining randomUUID directly on the crypto instance.
    }
    if (typeof cryptoObject.randomUUID !== 'function') {
      try {
        Object.defineProperty(cryptoObject, 'randomUUID', {
          value: fallback,
          configurable: true,
          writable: true,
        })
      } catch {
        // Frozen or non-configurable crypto object; randomUUID() still falls back safely.
      }
    }
  } catch {
    // Never abort app startup if host Web Crypto property getters throw.
  }
}
