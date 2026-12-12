import { useRef, useState } from 'react'
import { toDisplayWeight } from '../api'
import GuidelineSources from './GuidelineSources'
import Metric from './Metric'

const SECONDARY = ['fat', 'carbs', 'fiber', 'water', 'tdee', 'bmr', 'bmi', 'weekly_change_kg']

export default function Targets({ targets, units }) {
  const [sourcesFor, setSourcesFor] = useState(null) // { name, label } of the metric whose sources are open
  const openedFrom = useRef(null)
  const weekly = targets.weekly_change_kg.value
  const weeklyDisplay = `${weekly > 0 ? '+' : ''}${toDisplayWeight(weekly, units)} ${units === 'imperial' ? 'lb' : 'kg'}/wk`

  const openSources = (name, label) => {
    openedFrom.current = document.activeElement
    setSourcesFor({ name, label })
  }
  const closeSources = () => {
    setSourcesFor(null)
    openedFrom.current?.focus() // back to the button that opened it, not the top of the page
  }
  // A new weigh-in or goal can leave the open metric with no guidelines behind it.
  const guidelineKeys = sourcesFor ? targets[sourcesFor.name].guidelines ?? [] : []

  return (
    <section className="targets" aria-label="Daily targets">
      <div className="targets__headline">
        <Metric name="calories" metric={targets.calories} headline onSources={openSources} />
        <Metric name="protein" metric={targets.protein} headline onSources={openSources} />
      </div>
      <div className="targets__grid">
        {SECONDARY.map((key) => (
          <Metric
            key={key}
            name={key}
            metric={targets[key]}
            displayValue={key === 'weekly_change_kg' ? weeklyDisplay : undefined}
            onSources={openSources}
          />
        ))}
      </div>
      <p className="hint">
        Tap, click or hover any number (or press Enter) to see why it matters. Sources shows the research behind it.
      </p>
      {guidelineKeys.length > 0 && (
        <GuidelineSources key={sourcesFor.name} label={sourcesFor.label} guidelineKeys={guidelineKeys} onClose={closeSources} />
      )}
    </section>
  )
}
