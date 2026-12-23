import { useEffect, useState } from 'react'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import {
  createUser,
  listUsers,
  resetUserPassword,
  updateUser,
} from './adminApi'
import { useAuth } from './AuthContext'

const ROLES = ['admin', 'reviewer', 'read_only']

export default function AdminReviewersPage() {
  const { user: currentUser } = useAuth()
  const [users, setUsers] = useState(null)
  const [error, setError] = useState(null)
  const [feedback, setFeedback] = useState(null)
  const [refresh, setRefresh] = useState(0)
  const [createForm, setCreateForm] = useState({
    email: '', password: '', role: 'reviewer', reason: '',
  })
  const [rowRoles, setRowRoles] = useState({})
  const [rowReasons, setRowReasons] = useState({})
  const [resetForms, setResetForms] = useState({})

  useEffect(() => {
    const controller = new AbortController()
    listUsers()
      .then(setUsers)
      .catch((requestError) => {
        if (!controller.signal.aborted) setError(requestError)
      })
    return () => controller.abort()
  }, [refresh])

  async function perform(action, successMessage) {
    setFeedback(null)
    try {
      await action()
      setFeedback({ type: 'success', text: successMessage })
      setRefresh((value) => value + 1)
    } catch (requestError) {
      setFeedback({ type: 'error', text: apiErrorMessage(requestError) })
    }
  }

  function rowReason(userId) {
    return rowReasons[userId] || ''
  }

  return (
    <div className="admin-page">
      <div className="admin-page-heading">
        <div>
          <h1>Reviewers</h1>
          <p className="muted">
            Administrator-only account management. Reviewer identity is authenticated;
            roles are enforced by the backend.
          </p>
        </div>
      </div>

      {feedback && (
        <p className={feedback.type === 'error' ? 'form-error' : 'form-success'} role="status">
          {feedback.text}
        </p>
      )}

      <section className="panel">
        <h2>Create account</h2>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="new-email">Email</label>
            <input id="new-email" className="input" type="email" value={createForm.email}
                   onChange={(event) => setCreateForm({ ...createForm, email: event.target.value })} />
          </div>
          <div className="field">
            <label htmlFor="new-password">Initial password</label>
            <input id="new-password" className="input" type="password"
                   autoComplete="new-password" value={createForm.password}
                   onChange={(event) => setCreateForm({ ...createForm, password: event.target.value })} />
          </div>
          <div className="field">
            <label htmlFor="new-role">Role</label>
            <select id="new-role" className="input" value={createForm.role}
                    onChange={(event) => setCreateForm({ ...createForm, role: event.target.value })}>
              {ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
            </select>
          </div>
          <div className="field field-wide">
            <label htmlFor="new-reason">Reason</label>
            <input id="new-reason" className="input" value={createForm.reason}
                   onChange={(event) => setCreateForm({ ...createForm, reason: event.target.value })} />
          </div>
        </div>
        <div className="form-actions">
          <button type="button" className="button primary"
                  onClick={() => perform(
                    () => createUser(createForm),
                    `Account created for ${createForm.email}`,
                  )}>
            Create account
          </button>
        </div>
        <p className="muted small">
          Password policy: at least 12 characters using three of lowercase, uppercase,
          digit and symbol.
        </p>
      </section>

      {!users && !error && <LoadingState label="Loading accounts…" />}
      {error && <ErrorState title="Could not load accounts" message={apiErrorMessage(error)} />}

      {users && (
        <section className="panel">
          <h2>Accounts ({users.length})</h2>
          <div className="table-scroll">
            <table className="compare-table">
              <thead>
                <tr>
                  <th scope="col">Email</th>
                  <th scope="col">Role</th>
                  <th scope="col">Status</th>
                  <th scope="col">Reason</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {users.map((account) => (
                  <tr key={account.id}>
                    <td>
                      {account.email}
                      {account.id === currentUser.id && (
                        <span className="badge badge-info"> you</span>
                      )}
                    </td>
                    <td>
                      <select
                        className="input input-compact"
                        aria-label={`Role for ${account.email}`}
                        value={rowRoles[account.id] ?? account.role}
                        onChange={(event) => setRowRoles({
                          ...rowRoles, [account.id]: event.target.value,
                        })}
                      >
                        {ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
                      </select>
                    </td>
                    <td>
                      <span className={`badge ${account.is_active ? 'badge-neutral' : 'badge-warning'}`}>
                        {account.is_active ? 'active' : 'inactive'}
                      </span>
                    </td>
                    <td>
                      <input
                        className="input input-compact"
                        aria-label={`Reason for changes to ${account.email}`}
                        placeholder="Reason"
                        value={rowReason(account.id)}
                        onChange={(event) => setRowReasons({
                          ...rowReasons, [account.id]: event.target.value,
                        })}
                      />
                    </td>
                    <td>
                      <div className="inline-controls admin-row-actions">
                        <button type="button" className="button secondary"
                                onClick={() => perform(
                                  () => updateUser(account.id, {
                                    role: rowRoles[account.id] ?? account.role,
                                    reason: rowReason(account.id),
                                  }),
                                  `Role updated for ${account.email}`,
                                )}>
                          Save role
                        </button>
                        <button type="button" className="button secondary"
                                onClick={() => perform(
                                  () => updateUser(account.id, {
                                    is_active: !account.is_active,
                                    reason: rowReason(account.id),
                                  }),
                                  `Account ${account.is_active ? 'deactivated' : 'reactivated'}`,
                                )}>
                          {account.is_active ? 'Deactivate' : 'Reactivate'}
                        </button>
                        <details>
                          <summary>Reset password</summary>
                          <div className="reset-form">
                            <input
                              className="input input-compact" type="password"
                              aria-label={`New password for ${account.email}`}
                              placeholder="New password"
                              value={resetForms[account.id]?.password || ''}
                              onChange={(event) => setResetForms({
                                ...resetForms,
                                [account.id]: {
                                  ...resetForms[account.id],
                                  password: event.target.value,
                                },
                              })}
                            />
                            <button type="button" className="button secondary"
                                    onClick={() => perform(
                                      () => resetUserPassword(account.id, {
                                        new_password: resetForms[account.id]?.password || '',
                                        reason: rowReason(account.id),
                                      }),
                                      `Password reset for ${account.email}`,
                                    )}>
                              Reset
                            </button>
                          </div>
                        </details>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  )
}
