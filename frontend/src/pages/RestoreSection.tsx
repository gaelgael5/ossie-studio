import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { RestoreStatus } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { errorMessages, translateError } from '../errors'

// « Restaurer » une sauvegarde (epic 83f763af, ticket 2f779193) : l'archive téléchargée
// sur une autre instance (ou celle-ci) remplace toute l'instance.
//
// L'état se lit avec le jeton rendu à l'envoi : la restauration révoque toutes les
// sessions, et l'écran doit pourtant suivre la fin et dire ce qu'il faut revoir.
// L'interrogation continue tant que le serveur travaille (contrôle, restauration).

const POLL_MS = 1000
const WORKING = new Set(['inspecting', 'running'])

function megabytes(bytes: number): string {
  return (bytes / (1024 * 1024)).toFixed(1)
}

export function RestoreSection() {
  const { t, i18n } = useTranslation()
  const [file, setFile] = useState<File | null>(null)
  const [token, setToken] = useState('')
  const [status, setStatus] = useState<RestoreStatus | null>(null)
  const [sending, setSending] = useState(false)
  const [starting, setStarting] = useState(false)
  const [word, setWord] = useState('')
  const [error, setError] = useState<unknown>(null)
  const input = useRef<HTMLInputElement>(null)

  // Une archive déjà envoyée (page rechargée, autre onglet) reprend où elle en était.
  useEffect(() => {
    let live = true
    api
      .restoreStatus()
      .then((found) => {
        if (!live || !found.id || found.state === 'none') return
        setToken(found.id)
        setStatus(found)
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [])

  const state = status?.state
  useEffect(() => {
    if (!token || !state || !WORKING.has(state)) return
    const timer = window.setTimeout(() => {
      api
        .restoreStatus(token)
        .then(setStatus)
        // Pendant la bascule, le serveur peut ne pas répondre un instant : on réessaie.
        .catch(() => setStatus((current) => (current ? { ...current } : current)))
    }, POLL_MS)
    return () => window.clearTimeout(timer)
  }, [token, state, status])

  const send = async () => {
    if (!file) return
    setError(null)
    setSending(true)
    try {
      const { id } = await api.restoreUpload(file)
      setToken(id)
      setWord('')
      setStatus({ id, state: 'inspecting' })
    } catch (err) {
      setError(err)
    } finally {
      setSending(false)
    }
  }

  const start = async () => {
    setError(null)
    setStarting(true)
    try {
      setStatus(await api.restoreStart(token, word))
    } catch (err) {
      setError(err)
    } finally {
      setStarting(false)
    }
  }

  const discard = async () => {
    setError(null)
    try {
      await api.restoreDiscard()
    } catch (err) {
      setError(err)
      return
    }
    setToken('')
    setStatus(null)
    setFile(null)
    if (input.current) input.current.value = ''
  }

  const expected = t('restoreConfirmWord')
  const summary = status?.summary
  const failure = status?.error ? translateError(t, { error: status.error.code, error_args: status.error.args }) : ''

  return (
    <section className="panel stack" aria-label={t('restoreTitle')}>
      <h2>{t('restoreTitle')}</h2>
      <p>{t('restoreIntro')}</p>
      <p className="muted">{t('restoreMasterKey')}</p>
      <ErrorList messages={error ? errorMessages(t, error) : []} />

      {!state || state === 'none' || state === 'refused' || state === 'failed' ? (
        <div className="row">
          <input
            ref={input}
            type="file"
            accept=".zip,application/zip"
            aria-label={t('restoreFile')}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
          <BusyButton
            type="button"
            className="btn"
            busy={sending}
            busyText={t('restoreSending')}
            disabled={!file}
            onClick={() => void send()}
          >
            {t('restoreSend')}
          </BusyButton>
        </div>
      ) : null}

      {state === 'inspecting' ? (
        <p role="status">{t('restoreInspecting')}</p>
      ) : null}

      {state === 'refused' ? (
        <div className="banner banner-danger" role="alert">
          {t('restoreRefused', { reason: failure })}
        </div>
      ) : null}

      {state === 'ready' && summary ? (
        <div className="stack">
          <dl className="about-list">
            <dt>{t('restoreCreatedAt')}</dt>
            <dd>{new Date(summary.created_at).toLocaleString(i18n.language)}</dd>
            <dt>{t('restoreOssieVersion')}</dt>
            <dd>{summary.ossie_version}</dd>
            <dt>{t('restoreUsers')}</dt>
            <dd>{summary.users}</dd>
            <dt>{t('restoreSpaces')}</dt>
            <dd>{summary.spaces}</dd>
            <dt>{t('restoreSize')}</dt>
            <dd>{t('restoreMegabytes', { size: megabytes(summary.archive_bytes) })}</dd>
            <dt>{t('restorePublicUrl')}</dt>
            <dd>{summary.public_url || t('restoreNone')}</dd>
          </dl>
          {summary.schema_version < summary.instance_schema_version ? (
            <p className="muted">{t('restoreOlderSchema')}</p>
          ) : null}
          <p className="muted">{summary.your_account_present ? t('restoreYourAccount') : t('restoreNotYourAccount')}</p>
          <div className="banner banner-warn" role="note">
            {t('restoreWarning')}
          </div>
          <label className="stack">
            <span>{t('restoreTypeWord', { word: expected })}</span>
            <input className="input" value={word} onChange={(event) => setWord(event.target.value)} autoComplete="off" />
          </label>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-danger"
              busy={starting}
              busyText={t('restoreStarting')}
              disabled={word.trim().toUpperCase() !== expected.toUpperCase()}
              onClick={() => void start()}
            >
              {t('restoreStart')}
            </BusyButton>
            <button type="button" className="btn" onClick={() => void discard()}>
              {t('restoreDiscard')}
            </button>
          </div>
        </div>
      ) : null}

      {state === 'running' ? (
        <p role="status">
          {t(`restoreStep_${status?.step ?? 'preparing'}`, { defaultValue: t('restoreStep_preparing') })}
          {status?.total ? ` (${status.done ?? 0}/${status.total})` : ''}
        </p>
      ) : null}

      {state === 'failed' ? (
        <div className="banner banner-danger" role="alert">
          {status?.changed ? t('restoreFailedChanged', { reason: failure }) : t('restoreFailedUnchanged', { reason: failure })}
        </div>
      ) : null}

      {state === 'done' && status ? (
        <div className="stack" role="status">
          <div className="banner">{status.health_ok === false ? t('restoreDoneUnhealthy') : t('restoreDone')}</div>
          <h3>{t('restoreReviewTitle')}</h3>
          <ul>
            <li>{t('restoreReviewPublicUrl', { url: status.review?.public_url || t('restoreNone') })}</li>
            {(status.review?.oidc_connectors ?? []).length > 0 ? (
              <li>
                {t('restoreReviewOidc')}
                <ul>
                  {status.review?.oidc_connectors.map((c) => (
                    <li key={c.label}>
                      {c.label} — {c.issuer}
                    </li>
                  ))}
                </ul>
              </li>
            ) : null}
            <li>{t('restoreReviewSources')}</li>
          </ul>
          <div className="row">
            <button type="button" className="btn btn-primary" onClick={() => window.location.assign('/')}>
              {t('restoreSignInAgain')}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}
