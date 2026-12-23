import { Inbox } from 'lucide-react'

export default function EmptyState({ title, children }) {
  return (
    <div className="state-card">
      <Inbox size={22} aria-hidden="true" />
      <p className="state-title">{title}</p>
      {children && <div className="state-body">{children}</div>}
    </div>
  )
}
