// What each kind of paper is, in plain words: the names alone mean little to a non-scientist.
const KINDS = {
  guideline: 'Guideline from an expert body',
  position_stand: 'Position statement from an expert body',
  meta_analysis: 'Meta-analysis (combines the results of many studies)',
  systematic_review: 'Systematic review (a structured summary of the studies on one question)',
  review: 'Review article (experts summarising the research)',
}

/** Papers as links to PubMed. Only titles and links are shown; the papers themselves stay with their publishers. */
export default function PaperList({ papers }) {
  return (
    <ul className="papers">
      {papers.map((paper) => (
        <li key={paper.pmid}>
          <a href={paper.url} target="_blank" rel="noreferrer">
            {paper.title}
            <span className="visually-hidden"> (opens PubMed in a new tab)</span>
          </a>
          <span className="muted small">
            {[paper.journal, paper.year, KINDS[paper.tier]].filter(Boolean).join(' · ')}
          </span>
        </li>
      ))}
    </ul>
  )
}
