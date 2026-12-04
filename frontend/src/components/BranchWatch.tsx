import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router-dom'
import { api } from '../apiClient'
import type { BranchWatch, BranchWatchInput, OutdatedWatch, WatchBadge as WatchBadgeData } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'

// Surveillance des branches distantes (ticket ccb505f1). L'application vérifie à son
// rythme si la branche d'une source, ou la branche de base d'un espace, a avancé sur la
// forge, et le signale : badge « À mettre à jour » dans les listes, indicateur global
// dans l'en-tête. Elle ne lance jamais d'elle-même ni collecte ni mise à jour d'espace.

/** Fréquence de relecture de l'indicateur global : il suit les passes du serveur. */
export const OUTDATED_REFRESH_MS = 60_000

/** La cause d'un échec de vérification, en clair. */
export function watchCause(t: TFunction, code: string | null): string {
  return t(`watchCause.${code ?? 'unknown'}`, { defaultValue: t('watchCause.unknown', { code: code ?? '' }) })
}

/** Badge « À mettre à jour » (et son nombre de commits quand la forge le donne). */
export function WatchBadge({ watch }: { watch?: WatchBadgeData | null }) {
  const { t } = useTranslation()
  if (!watch?.outdated) return null
  const label =
    typeof watch.behind_by === 'number' && watch.behind_by > 0
      ? t('watchBadgeBehind', { count: watch.behind_by })
      : t('watchBadge')
  return (
    <span className="badge badge-warn" title={t('watchBadgeTitle')}>
      {label}
    </span>
  )
}

type WatchTarget =
  | { kind: 'source'; spaceId: string; branchId: string; slug: string }
  | { kind: 'space'; spaceId: string }

function watchKey(target: WatchTarget): unknown[] {
  return target.kind === 'source'
    ? ['branchWatch', 'source', target.spaceId, target.branchId, target.slug]
    : ['branchWatch', 'space', target.spaceId]
}

/** Le bloc « Surveillance » d'une source Git ou d'un espace : réglage du flux, résultat
 * de la dernière vérification, et les gestes « Vérifier maintenant » (et, pour un
 * espace, « Mettre à jour depuis la forge »). En lecture seule sans le droit de modifier. */
export function WatchPanel({ target }: { target: WatchTarget }) {
  const { t, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  const [draft, setDraft] = useState<BranchWatchInput | null>(null)
  const key = watchKey(target)
  const watch = useQuery({
    queryKey: key,
    queryFn: () =>
      target.kind === 'source'
        ? api.getSourceWatch(target.spaceId, target.branchId, target.slug)
        : api.getSpaceWatch(target.spaceId),
    retry: false,
  })
  const data = watch.data
  const form: BranchWatchInput | null =
    draft ?? (data ? { enabled: data.enabled, interval_minutes: data.interval_minutes, feed_secret_slug: data.feed_secret_slug } : null)

  // Ce qui montre le signalement ailleurs : les listes et l'indicateur de l'en-tête.
  const refresh = async (next: BranchWatch) => {
    queryClient.setQueryData(key, next)
    await Promise.all(
      ['sources', 'spaces', 'outdatedWatches'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
    )
  }
  const onError = (err: unknown) => {
    setNotice('')
    setMessages(errorMessages(t, err))
  }
  const save = useMutation({
    mutationFn: (body: BranchWatchInput) =>
      target.kind === 'source'
        ? api.saveSourceWatch(target.spaceId, target.branchId, target.slug, body)
        : api.saveSpaceWatch(target.spaceId, body),
    onSuccess: async (next) => {
      setMessages([])
      setDraft(null)
      setNotice(t('watchSaved'))
      await refresh(next)
    },
    onError,
  })
  const check = useMutation({
    mutationFn: () =>
      target.kind === 'source'
        ? api.checkSourceWatch(target.spaceId, target.branchId, target.slug)
        : api.checkSpaceWatch(target.spaceId),
    onSuccess: async (next) => {
      setMessages([])
      setNotice('')
      await refresh(next)
    },
    onError,
  })
  // Geste volontaire de la personne : réaligner la copie de l'espace sur sa base.
  const update = useMutation({
    mutationFn: () => api.updateSpaceFromBase(target.spaceId),
    onSuccess: async (next) => {
      setMessages([])
      setNotice(t('watchSpaceUpdated'))
      await refresh(next)
    },
    onError,
  })

  const formatDate = (iso: string) =>
    new Intl.DateTimeFormat(i18n.resolvedLanguage, { dateStyle: 'medium', timeStyle: 'short' }).format(
      new Date(iso),
    )

  if (watch.isError) {
    return (
      <section className="panel stack stack-tight" aria-label={t('watchTitle')}>
        <p className="panel-label">{t('watchTitle')}</p>
        <ErrorList messages={errorMessages(t, watch.error)} />
      </section>
    )
  }
  if (!data || !form) return null
  const readOnly = !data.can_edit
  const configured = data.status !== 'never_checked' || data.enabled
  const intro = target.kind === 'source' ? t('watchIntroSource') : t('watchIntroSpace')

  return (
    <section className="panel stack stack-tight" aria-label={t('watchTitle')}>
      <div className="row">
        <p className="panel-label">{t('watchTitle')}</p>
        <WatchBadge watch={data} />
      </div>
      <p className="muted small">{intro}</p>
      {data.repository || data.branch ? (
        <p className="small">
          {t('watchTarget')} <code>{`${data.repository} @ ${data.branch}`}</code>
        </p>
      ) : null}
      <ErrorList messages={messages} />
      {readOnly ? <p className="muted small">{t('watchReadOnly')}</p> : null}

      {/* noValidate : le refus d'un intervalle trop court vient du serveur, traduit et
          avec le minimum, plutôt que de la bulle du navigateur. */}
      <form
        className="stack stack-tight measure"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          setNotice('')
          setMessages([])
          save.mutate({
            ...form,
            interval_minutes: Number.isFinite(form.interval_minutes) ? form.interval_minutes : 0,
          })
        }}
      >
        <label className="row small">
          <input
            type="checkbox"
            checked={form.enabled}
            disabled={readOnly}
            onChange={(e) => setDraft({ ...form, enabled: e.target.checked })}
          />
          {t('watchEnabled')}
        </label>
        <div className="field">
          <label className="field-label" htmlFor={`watch-interval-${target.kind}`}>
            {t('watchInterval')}
          </label>
          <input
            id={`watch-interval-${target.kind}`}
            className="input"
            type="number"
            min={data.min_interval_minutes}
            step={1}
            value={Number.isFinite(form.interval_minutes) ? form.interval_minutes : ''}
            disabled={readOnly}
            onChange={(e) => setDraft({ ...form, interval_minutes: e.target.valueAsNumber })}
          />
          <span className="field-hint">
            {t('watchIntervalHint', { minimum: data.min_interval_minutes, default: data.default_interval_minutes })}
          </span>
        </div>
        {data.needs_feed_token ? (
          <div className="field">
            <label className="field-label" htmlFor={`watch-feed-${target.kind}`}>
              {t('watchFeedSecret')}
            </label>
            {readOnly ? (
              <span id={`watch-feed-${target.kind}`} className="mono">
                {data.feed_secret_slug ?? '—'}
              </span>
            ) : (
              <select
                id={`watch-feed-${target.kind}`}
                className="select"
                value={form.feed_secret_slug ?? ''}
                onChange={(e) => setDraft({ ...form, feed_secret_slug: e.target.value || null })}
              >
                <option value="">{t('watchFeedSecretNone')}</option>
                {data.feed_secrets.map((s) => (
                  <option key={s.slug} value={s.slug}>
                    {s.label ? `${s.label} (${s.slug})` : s.slug}
                  </option>
                ))}
              </select>
            )}
            <span className="field-hint">
              {!readOnly && data.feed_secrets.length === 0 ? t('watchFeedSecretEmpty') : t('watchFeedSecretHint')}
            </span>
          </div>
        ) : null}
        {readOnly ? null : (
          <div className="row">
            <BusyButton type="submit" className="btn btn-primary btn-sm" busy={save.isPending} busyText={t('watchSaving')}>
              {t('watchSave')}
            </BusyButton>
          </div>
        )}
      </form>

      <div className="stack stack-tight" role="status" aria-label={t('watchLastResult')}>
        <p className="small">
          {data.last_checked_at ? t('watchLastCheck', { date: formatDate(data.last_checked_at) }) : t('watchNeverChecked')}
          {data.enabled && data.next_check_at ? (
            <span className="muted"> · {t('watchNextCheck', { date: formatDate(data.next_check_at) })}</span>
          ) : null}
        </p>
        {data.status === 'error' ? (
          <p className="text-danger small">{t('watchStatusError', { cause: watchCause(t, data.error_code) })}</p>
        ) : data.outdated ? (
          <p className="text-warn small">
            {t('watchStatusOutdated')}{' '}
            {target.kind === 'source' ? t('watchSourceHowTo') : t('watchSpaceHowTo')}
          </p>
        ) : data.status === 'ok' ? (
          <p className="text-ok small">{t('watchStatusOk')}</p>
        ) : null}
        {!data.enabled && configured ? <p className="muted small">{t('watchDisabled')}</p> : null}
        {data.remote_commit ? (
          <p className="muted small mono">
            {t('watchCommits', {
              known: data.known_commit ? data.known_commit.slice(0, 8) : '—',
              remote: data.remote_commit.slice(0, 8),
            })}
          </p>
        ) : null}
      </div>
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {readOnly ? null : (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={check.isPending}
            busyText={t('watchChecking')}
            disabled={!data.enabled}
            onClick={() => {
              setNotice('')
              setMessages([])
              check.mutate()
            }}
          >
            {t('watchCheckNow')}
          </BusyButton>
          {target.kind === 'space' ? (
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={update.isPending}
              busyText={t('watchUpdating')}
              disabled={!data.outdated}
              title={t('watchUpdateSpaceHint')}
              onClick={() => {
                setNotice('')
                setMessages([])
                update.mutate()
              }}
            >
              {t('watchUpdateSpace')}
            </BusyButton>
          ) : null}
        </div>
      )}
    </section>
  )
}

function outdatedHref(w: OutdatedWatch): string {
  return w.kind === 'space'
    ? `/spaces/${w.space_id}`
    : `/sources/${encodeURIComponent(w.source_slug)}?espace=${encodeURIComponent(w.space_id)}`
}

/** L'indicateur global de l'en-tête : le nombre de sources et d'espaces à mettre à
 * jour (que la personne peut voir), et la liste qui y mène. Caché à zéro. */
export function OutdatedWatchesIndicator() {
  const { t } = useTranslation()
  const location = useLocation()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const outdated = useQuery({
    queryKey: ['outdatedWatches'],
    queryFn: api.listOutdatedWatches,
    refetchInterval: OUTDATED_REFRESH_MS,
    retry: false,
  })

  useEffect(() => {
    setOpen(false)
  }, [location.pathname])

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const count = outdated.data?.count ?? 0
  if (count === 0) return null
  return (
    <div className="topnav-dropdown" ref={ref}>
      <button
        type="button"
        className="topnav-item"
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={t('watchIndicator', { count })}
        title={t('watchIndicator', { count })}
        onClick={() => setOpen((v) => !v)}
      >
        {t('watchIndicatorShort')}
        <span className="topnav-badge">{count}</span>
      </button>
      {open ? (
        <div className="topnav-dropdown-menu" role="menu">
          {(outdated.data?.watches ?? []).map((w) => (
            <Link key={`${w.kind}-${w.space_id}-${w.source_slug}`} to={outdatedHref(w)} role="menuitem">
              {w.kind === 'space'
                ? t('watchIndicatorSpace', { space: w.space_name })
                : t('watchIndicatorSource', { label: w.label || w.source_slug, space: w.space_name })}
              <span className="muted small">
                {' · '}
                {typeof w.behind_by === 'number' && w.behind_by > 0
                  ? t('watchBadgeBehind', { count: w.behind_by })
                  : t('watchBadge')}
              </span>
            </Link>
          ))}
        </div>
      ) : null}
    </div>
  )
}
