// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'

import { ensureCryptoRandomUUID, formatUuidV4FromBytes, randomUUID, type UuidV4 } from './uuid'

const UUID_V4_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

describe('uuid plain-HTTP fallback', () => {
  it('formats 16 bytes into an RFC 4122 version 4 variant 1 UUID', () => {
    const bytes = Uint8Array.from([
      0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0xff, 0x77, 0xff, 0x99, 0xaa, 0xbb, 0xcc, 0xdd, 0xee,
      0xff,
    ])
    const id = formatUuidV4FromBytes(bytes)
    expect(id).toBe('00112233-4455-4f77-bf99-aabbccddeeff')
    expect(id).toMatch(UUID_V4_RE)
  })

  it('uses native crypto.randomUUID when present', () => {
    const expected: UuidV4 = '12345678-1234-4234-8234-123456789abc'
    const randomUuidSpy = vi.fn(() => expected)
    const getRandomValuesSpy = vi.fn((array: Uint8Array) => array)
    expect(
      randomUUID({
        randomUUID: randomUuidSpy,
        getRandomValues: getRandomValuesSpy,
      }),
    ).toBe(expected)
    expect(randomUuidSpy).toHaveBeenCalledOnce()
    expect(getRandomValuesSpy).not.toHaveBeenCalled()
  })

  it('falls back to crypto.getRandomValues when crypto.randomUUID is omitted on plain HTTP', () => {
    const getRandomValues = vi.fn((array: Uint8Array): Uint8Array => {
      for (let i = 0; i < array.length; i += 1) array[i] = i * 17
      return array
    })
    const id = randomUUID({ getRandomValues })
    expect(getRandomValues).toHaveBeenCalledOnce()
    expect(id).toMatch(UUID_V4_RE)
  })

  it('installs crypto.randomUUID polyfill on insecure contexts and dispatches per receiver and detached', () => {
    class InsecureCrypto {
      calls = 0
      getRandomValues(array: Uint8Array): Uint8Array {
        this.calls += 1
        for (let i = 0; i < array.length; i += 1) array[i] = (i * 29 + 7) & 0xff
        return array
      }
    }
    const c1 = new InsecureCrypto() as InsecureCrypto & { randomUUID?: () => UuidV4 }
    const c2 = new InsecureCrypto() as InsecureCrypto & { randomUUID?: () => UuidV4 }
    ensureCryptoRandomUUID({
      crypto: c1,
      Crypto: InsecureCrypto as unknown as { readonly prototype?: { randomUUID?: () => UuidV4 } },
    })
    expect(typeof c1.randomUUID).toBe('function')
    expect(c2.randomUUID!()).toMatch(UUID_V4_RE)
    expect(c1.calls).toBe(0)
    expect(c2.calls).toBe(1)
    const detached = c1.randomUUID!
    expect(detached()).toMatch(UUID_V4_RE)
    expect(c1.calls).toBe(1)
  })

  it('does not throw when Crypto.prototype and crypto instance are frozen or non-configurable', () => {
    class LockedCrypto {
      getRandomValues(array: Uint8Array): Uint8Array {
        for (let i = 0; i < array.length; i += 1) array[i] = (i * 13 + 3) & 0xff
        return array
      }
    }
    Object.freeze(LockedCrypto.prototype)
    const frozenInstance = Object.freeze(new LockedCrypto())
    expect(() =>
      ensureCryptoRandomUUID({
        crypto: frozenInstance,
        Crypto: LockedCrypto as unknown as { readonly prototype?: { randomUUID?: () => UuidV4 } },
      }),
    ).not.toThrow()
    expect(randomUUID(frozenInstance)).toMatch(UUID_V4_RE)

    const nonConfigurable: {
      randomUUID?: () => UuidV4
      getRandomValues: (array: Uint8Array) => Uint8Array
    } = {
      getRandomValues: (array: Uint8Array) => array,
    }
    Object.defineProperty(nonConfigurable, 'randomUUID', {
      value: undefined,
      configurable: false,
      writable: false,
    })
    expect(() => ensureCryptoRandomUUID({ crypto: nonConfigurable })).not.toThrow()
    expect(randomUUID(nonConfigurable)).toMatch(UUID_V4_RE)
  })

  it('does not throw when crypto, randomUUID, getRandomValues, or Crypto getters throw', () => {
    const throwingCryptoGetter = {}
    Object.defineProperty(throwingCryptoGetter, 'crypto', {
      get() {
        throw new Error('crypto getter blocked')
      },
    })
    expect(() => ensureCryptoRandomUUID(throwingCryptoGetter)).not.toThrow()

    const throwingRandomUuidGetter = {
      getRandomValues: (array: Uint8Array): Uint8Array => {
        for (let i = 0; i < array.length; i += 1) array[i] = (i * 11 + 1) & 0xff
        return array
      },
    } as { randomUUID?: () => UuidV4; getRandomValues: (array: Uint8Array) => Uint8Array }
    Object.defineProperty(throwingRandomUuidGetter, 'randomUUID', {
      get() {
        throw new Error('randomUUID requires secure context')
      },
    })
    expect(() => ensureCryptoRandomUUID({ crypto: throwingRandomUuidGetter })).not.toThrow()
    expect(randomUUID(throwingRandomUuidGetter)).toMatch(UUID_V4_RE)

    const throwingGetRandomValuesGetter = {} as {
      getRandomValues?: (array: Uint8Array) => Uint8Array
    }
    Object.defineProperty(throwingGetRandomValuesGetter, 'getRandomValues', {
      get() {
        throw new Error('getRandomValues getter blocked')
      },
    })
    expect(() => ensureCryptoRandomUUID({ crypto: throwingGetRandomValuesGetter })).not.toThrow()

    const instanceWithThrowingCtor: {
      randomUUID?: () => UuidV4
      getRandomValues: (array: Uint8Array) => Uint8Array
    } = {
      getRandomValues: (array: Uint8Array) => array,
    }
    const targetWithThrowingCryptoCtor: {
      crypto: typeof instanceWithThrowingCtor
      Crypto?: { readonly prototype?: { randomUUID?: () => UuidV4 } }
    } = { crypto: instanceWithThrowingCtor }
    Object.defineProperty(targetWithThrowingCryptoCtor, 'Crypto', {
      get() {
        throw new Error('Crypto constructor getter blocked')
      },
    })
    expect(() => ensureCryptoRandomUUID(targetWithThrowingCryptoCtor)).not.toThrow()
    expect(typeof instanceWithThrowingCtor.randomUUID).toBe('function')
    expect(instanceWithThrowingCtor.randomUUID!()).toMatch(UUID_V4_RE)
  })
})
