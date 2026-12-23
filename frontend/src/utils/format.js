function trimDecimal(value) {
  const text = String(value)
  if (!text.includes('.')) return text
  return text.replace(/0+$/, '').replace(/\.$/, '')
}

export function formatMoney(value, currency = 'INR') {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  if (Number.isNaN(number)) return String(value)
  try {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: currency || 'INR',
      maximumFractionDigits: 2,
    }).format(number)
  } catch {
    return `${number.toFixed(2)} ${currency || ''}`.trim()
  }
}

export function formatStrength(entry) {
  if (!entry) return 'Not specified'
  const value = entry.strength_value
  if (value === null || value === undefined || value === '') {
    return 'Strength not specified'
  }
  const unit = entry.strength_unit || ''
  let text = `${trimDecimal(value)} ${unit}`.trim()
  if (entry.denominator_value || entry.denominator_unit) {
    const denominator = [
      entry.denominator_value === null || entry.denominator_value === undefined
        ? ''
        : trimDecimal(entry.denominator_value),
      entry.denominator_unit || '',
    ].filter(Boolean).join(' ')
    text += ` / ${denominator}`
  }
  return text
}

export function formatCount(value) {
  if (value === null || value === undefined) return '0'
  return new Intl.NumberFormat('en-IN').format(Number(value))
}

/** Explicitly show missing values instead of hiding them. */
export function orNotSpecified(value) {
  if (value === null || value === undefined || value === '') return 'Not specified'
  return value
}
