import { describe, expect, it } from 'vitest'

import { formatMoney, formatStrength, orNotSpecified } from '../utils/format'

describe('formatMoney', () => {
  it('formats a package price with its currency', () => {
    expect(formatMoney('223.42', 'INR')).toContain('223.42')
  })

  it('returns null when no price exists', () => {
    expect(formatMoney(null, 'INR')).toBeNull()
    expect(formatMoney('', 'INR')).toBeNull()
  })
})

describe('formatStrength', () => {
  it('trims database decimals', () => {
    expect(formatStrength({ strength_value: '500.0000', strength_unit: 'mg' }))
      .toBe('500 mg')
  })

  it('keeps concentration denominators', () => {
    expect(formatStrength({
      strength_value: '30', strength_unit: 'mg',
      denominator_value: '5', denominator_unit: 'ml',
    })).toBe('30 mg / 5 ml')
  })

  it('keeps percentage basis', () => {
    expect(formatStrength({ strength_value: '25', strength_unit: '% w/w' }))
      .toBe('25 % w/w')
  })

  it('never hides a missing strength', () => {
    expect(formatStrength({ strength_value: null, strength_unit: 'mg' }))
      .toBe('Strength not specified')
  })
})

describe('orNotSpecified', () => {
  it('shows missing values explicitly', () => {
    expect(orNotSpecified('')).toBe('Not specified')
    expect(orNotSpecified(null)).toBe('Not specified')
    expect(orNotSpecified('tablet')).toBe('tablet')
  })
})
