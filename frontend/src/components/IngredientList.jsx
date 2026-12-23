import { FlaskConical } from 'lucide-react'

import { formatStrength, orNotSpecified } from '../utils/format'

export default function IngredientList({
  ingredients,
  emptyLabel = 'No ingredient information available.',
}) {
  if (!ingredients?.length) return <p className="muted">{emptyLabel}</p>
  return (
    <ul className="ingredient-list">
      {ingredients.map((ingredient, index) => (
        <li className="ingredient-row" key={`${ingredient.name}-${index}`}>
          <FlaskConical size={16} aria-hidden="true" />
          <span className="ingredient-name">{orNotSpecified(ingredient.name)}</span>
          <span className="ingredient-strength">{formatStrength(ingredient)}</span>
        </li>
      ))}
    </ul>
  )
}
