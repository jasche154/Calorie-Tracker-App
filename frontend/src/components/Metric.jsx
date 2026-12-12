import { useId, useState } from 'react'

const LABELS = {
  calories: 'Calories',
  protein: 'Protein',
  fat: 'Fat',
  carbs: 'Carbs',
  fiber: 'Fiber',
  water: 'Water',
  bmr: 'BMR',
  tdee: 'Maintenance (TDEE)',
  bmi: 'BMI',
  weekly_change_kg: 'Weekly change',
}

/**
 * A metric card. Hover, keyboard focus, or a tap/click shows why the metric matters.
 * A number that rests on guidelines also gets a quiet "Sources" button. It sits beside the
 * card, not inside it: the card is itself a button, and a button cannot hold another.
 */
export default function Metric({ name, metric, headline = false, displayValue, onSources }) {
  const tipId = useId()
  const [isOpen, setIsOpen] = useState(false)
  const toggle = () => setIsOpen((open) => !open)
  const label = LABELS[name] ?? name
  const hasSources = Boolean(onSources) && metric.guidelines?.length > 0
  return (
    <div className={`metric-slot ${isOpen ? 'is-open' : ''}`}>
      <div
        className={`metric ${headline ? 'metric--headline' : ''} ${isOpen ? 'is-open' : ''} ${hasSources ? 'metric--sourced' : ''}`}
        role="button"
        tabIndex={0}
        aria-expanded={isOpen}
        aria-describedby={tipId}
        data-metric={name}
        onClick={toggle}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle() }
        }}
      >
        <span className="metric__label">{label}</span>
        <span className="metric__value">
          {displayValue ?? metric.value.toLocaleString()} <small>{displayValue ? '' : metric.unit}</small>
        </span>
        <span role="tooltip" id={tipId} className="metric__tip">
          {metric.why}
        </span>
      </div>
      {hasSources && (
        <button type="button" className="metric__sources" aria-label={`Sources for ${label}`} onClick={() => onSources(name, label)}>
          Sources
        </button>
      )}
    </div>
  )
}
