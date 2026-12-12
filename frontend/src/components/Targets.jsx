import { useEffect, useRef, useState } from 'react'
import { toDisplayWeight } from '../api'
import GuidelineSources from './GuidelineSources'
import Metric from './Metric'

const SECONDARY = ['fat', 'carbs', 'fiber', 'water', 'tdee', 'bmr', 'bmi', 'weekly_change_kg']

export default function Targets({ targets, units }) {
  const [sourcesFor, setSourcesFor] = useState(null) // { name, label } of the metric whose sources are open
  const opened = useRef(null) // { name, button }: what opened the panel last, to send focus back there
  const sectionRef = useRef(null)
  const weekly = targets.weekly_change_kg.value
  const weeklyDisplay = `${weekly > 0 ? '+' : ''}${toDisplayWeight(weekly, units)} ${units === 'imperial' ? 'lb' : 'kg'}/wk`

  const guidelineKeys = sourcesFor ? targets[sourcesFor.name].guidelines ?? [] : []
  // A new weigh-in or goal can leave the open metric with no guidelines behind it. The panel then has
  // nothing to show: close it for good, so it does not spring back open on a later change.
  if (sourcesFor && guidelineKeys.length === 0) setSourcesFor(null)

  const isOpen = sourcesFor !== null
  useEffect(() => {
    // When the panel goes away with the focus inside it, the focus falls to the top of the page.
    // Someone who was typing elsewhere keeps their place.
    if (isOpen || !opened.current || document.activeElement !== document.body) return
    const { name, button } = opened.current
    // The button is gone too when its metric lost its sources; the metric's card is the nearest thing.
    const target = button.isConnected ? button : sectionRef.current?.querySelector(`[data-metric="${name}"]`)
    target?.focus()
  }, [isOpen])

  const openSources = (name, label) => {
    opened.current = { name, button: document.activeElement }
    setSourcesFor({ name, label })
  }

  return (
    <section className="targets" aria-label="Daily targets" ref={sectionRef}>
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
        <GuidelineSources
          key={sourcesFor.name} label={sourcesFor.label} guidelineKeys={guidelineKeys} onClose={() => setSourcesFor(null)}
        />
      )}
    </section>
  )
}
