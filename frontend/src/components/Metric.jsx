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

/** A metric card. Hover, keyboard focus, or a tap/click shows why the metric matters. */
export default function Metric({ name, metric, headline = false, displayValue }) {
  const tipId = useId()
  const [isOpen, setIsOpen] = useState(false)
  const toggle = () => setIsOpen((open) => !open)
  return (
    <div
      className={`metric ${headline ? 'metric--headline' : ''} ${isOpen ? 'is-open' : ''}`}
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
      <span className="metric__label">{LABELS[name] ?? name}</span>
      <span className="metric__value">
        {displayValue ?? metric.value.toLocaleString()} <small>{displayValue ? '' : metric.unit}</small>
      </span>
      <span role="tooltip" id={tipId} className="metric__tip">
        {metric.why}
      </span>
    </div>
  )
}
