import { TriangleAlert } from 'lucide-react'

export default function ErrorState({ title = 'Something went wrong', message, onRetry }) {
  return (
    <div className="state-card state-error" role="alert">
      <TriangleAlert size={22} aria-hidden="true" />
      <p className="state-title">{title}</p>
      {message && <p className="state-body">{message}</p>}
      {onRetry && (
        <button type="button" className="button secondary" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  )
}
