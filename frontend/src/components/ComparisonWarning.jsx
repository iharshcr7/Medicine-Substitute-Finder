import { ShieldAlert } from 'lucide-react'

export default function ComparisonWarning({ title, text, tone = 'warning' }) {
  return (
    <div className={`warning-box warning-${tone}`} role="note">
      <ShieldAlert size={18} aria-hidden="true" />
      <div>
        {title && <p className="warning-title">{title}</p>}
        {text && <p className="warning-text">{text}</p>}
      </div>
    </div>
  )
}
