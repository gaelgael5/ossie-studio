import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DomainChange, RawHistoryChange, ReviewObjectItem, ReviewResult } from '../apiClient'
import { errorMessages } from '../errors'
import { formatDateTime } from '../format'
import { DomainChangesNotice } from '../components/DomainChangesNotice'
import { ErrorList } from '../components/ErrorList'
import { ASSET, REVIEW, useKindRights } from '../kindRights'
import { useRawReadOnly } from './rawReadOnly'
import { refreshAfterDraftWrite } from '../draftRefresh'

// Onglet « Changements » de l'aperçu, en deux temps :
// 1. ce que la dernière collecte a changé dans l'objet, raw en base comparé à la
//    collecte précédente (ticket docflow e9016242) — la même référence que les
//    badges « nouveau / modifié », quelle que soit la vue ;
// 2. la revue de la curation (epic « Curation dans l'explorateur raw »), réduite à
//    l'objet affiché : le brut comparé à l'asset (ticket aad1d3c6). Les décisions
//    s'appliquent à cet objet seul, dans mon brouillon ; un changement appliqué
//    disparaît de la liste.

const STALE_MS = 30_000

/** Une ligne lisible d'un changement de schéma (collecte ou historique). */
export function changeText(
  t: (k: string, o?: Record<string, unknown>) => string,
  c: RawHistoryChange,
): string {
  return t(`rawChange.${c.code}`, {
    field: c.field,
    before: c.before,
    after: c.after,
    state: c.required ? t('rawRequired') : t('rawOptional'),
  })
}

/** Les changements de l'objet `file` à la dernière collecte (raw en base). */
export function useCollectChanges(spaceId: string, branchId: string, slug: string, file: string) {
  return useQuery({
    queryKey: ['rawCollectChanges', spaceId, branchId, slug, file],
    queryFn: () => api.getRawObjectChanges(spaceId, branchId, slug, file),
    staleTime: STALE_MS,
    retry: false,
  })
}

/** Les changements de l'objet `file` : dernière collecte, puis revue de la curation. */
export function useObjectChanges(spaceId: string, branchId: string, slug: string, file: string) {
  const collect = useCollectChanges(spaceId, branchId, slug, file)
  const review = useQuery({
    queryKey: ['review', spaceId, branchId, slug],
    queryFn: () => api.getReview(spaceId, branchId, slug),
    staleTime: STALE_MS,
    retry: false,
  })
  const data = review.data
  const found = data?.objects.find((o) => o.path === file)
  // Objet nouveau de mon brouillon : « Créer un asset » couvre déjà le cas, le
  // répéter dans cet onglet serait du bruit.
  const item = found && found.status !== 'new' ? found : undefined
  const reviewCount = !data
    ? undefined
    : !item
      ? 0
      : item.status === 'retained-touched'
        ? item.fields.length
        : 1
  // Objet absent de la base (pas encore collecté) : rien à compter de ce côté.
  const collectCount = collect.isError
    ? 0
    : !collect.data
      ? undefined
      : collect.data.state === 'unchanged'
        ? 0
        : Math.max(collect.data.changes.length, 1)
  const count =
    reviewCount === undefined || collectCount === undefined ? undefined : reviewCount + collectCount
  return { collect, review, item, count }
}

/** Partie « Depuis la collecte précédente » de l'onglet. */
function CollectChanges({
  spaceId,
  branchId,
  slug,
  file,
}: {
  spaceId: string
  branchId: string
  slug: string
  file: string
}) {
  const { t, i18n } = useTranslation()
  const collect = useCollectChanges(spaceId, branchId, slug, file)
  if (collect.isError) return <ErrorList messages={errorMessages(t, collect.error)} />
  if (!collect.data) {
    return (
      <p aria-busy="true">
        <span className="spinner spinner-sm" aria-hidden="true" /> {t('rawLoading')}
      </p>
    )
  }
  const { state, changes, collected_at } = collect.data
  const date = formatDateTime(collected_at, i18n.language) ?? collected_at
  if (state === 'unchanged') {
    return <p className="muted">{t('rawCollectUnchanged', { date })}</p>
  }
  return (
    <>
      <p className="muted small">
        {t(state === 'new' ? 'rawCollectNew' : 'rawCollectModified', { date })}
      </p>
      {changes.length === 0 ? (
        <p className="muted small">{t('rawCollectNoReadableChange')}</p>
      ) : (
        <ul className="raw-changes">
          {changes.map((c, i) => (
            <li key={i}>{changeText(t, c)}</li>
          ))}
        </ul>
      )}
    </>
  )
}

export function ChangesTab(props: { spaceId: string; branchId: string; slug: string; file: string }) {
  const { t } = useTranslation()
  return (
    <div className="stack">
      <section className="stack stack-tight">
        <h3 className="small">{t('rawCollectChangesTitle')}</h3>
        <CollectChanges {...props} />
      </section>
      <section className="stack stack-tight">
        <h3 className="small">{t('rawReviewChangesTitle')}</h3>
        <ReviewChanges {...props} />
      </section>
    </div>
  )
}

function bodyFor(data: ReviewResult, item: ReviewObjectItem, checked: Record<string, boolean>) {
  const pick = (change: string) =>
    item.fields
      .filter((f) => f.change === change && checked[f.name])
      .map((f) => ({ path: item.path, name: f.name }))
  const objectChosen = !!checked['']
  return {
    head_sha: data.head_sha,
    apply_fields: pick('changed'),
    take_fields: pick('appeared'),
    remove_fields: pick('disappeared'),
    remove_objects: item.status === 'object-disappeared' && objectChosen ? [item.path] : [],
    retain_objects: item.status === 'new' && objectChosen ? [item.path] : [],
  }
}

/** Partie « Revue de la curation » de l'onglet. */
function ReviewChanges({
  spaceId,
  branchId,
  slug,
  file,
}: {
  spaceId: string
  branchId: string
  slug: string
  file: string
}) {
  const { t } = useTranslation()
  // « Relire / valider » sur Asset (ticket 6aee9bd6) ; sans réglage, `curation:review`.
  // Décisions écrites dans le brouillon : pas sur une source qu'il ne déclare pas (ticket 490a4b3c).
  const readOnly = useRawReadOnly()
  const canDecide = useKindRights(spaceId)(ASSET, REVIEW) && !readOnly
  const queryClient = useQueryClient()
  const { review, item } = useObjectChanges(spaceId, branchId, slug, file)
  const [checked, setChecked] = useState<Record<string, boolean>>({})
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  // Ce que la revue appliquée a fait suivre aux datasets dérivés (ticket f4cf2f77).
  const [domainChanges, setDomainChanges] = useState<DomainChange[]>([])

  const apply = useMutation({
    mutationFn: () =>
      api.applyReview(spaceId, branchId, slug, bodyFor(review.data!, item!, checked)),
    onSuccess: async (result) => {
      setChecked({})
      setMessages([])
      setNotice(t('rawChangesApplied'))
      setDomainChanges(result.domain_changes ?? [])
      // Compteur du brouillon (ticket aa63e0f2) ; « curation » ne nommait aucune lecture.
      await refreshAfterDraftWrite(queryClient, [
        'review', 'rawObject', 'rawFolder', 'rawSearch', 'curationAssets', 'curationAsset', 'domain', 'domains',
      ])
    },
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  if (review.isError) return <ErrorList messages={errorMessages(t, review.error)} />
  if (!review.data) {
    return (
      <p aria-busy="true">
        <span className="spinner spinner-sm" aria-hidden="true" /> {t('rawLoading')}
      </p>
    )
  }
  if (!item) {
    return (
      <>
        {notice ? <p role="status">{notice}</p> : null}
        <DomainChangesNotice changes={domainChanges} />
        <p className="muted">{t('reviewNothing')}</p>
      </>
    )
  }
  const chosen = Object.values(checked).filter(Boolean).length
  const toggle = (key: string) => setChecked((c) => ({ ...c, [key]: !c[key] }))
  const actionLabel = (change: string) =>
    change === 'changed'
      ? t('reviewApplyField')
      : change === 'appeared'
        ? t('reviewTakeField')
        : t('reviewRemoveField')

  return (
    <div className="stack stack-tight raw-changes">
      <p className="muted small">{t('rawChangesIntro')}</p>
      <ErrorList messages={messages} />
      {notice ? <p role="status">{notice}</p> : null}
      <DomainChangesNotice changes={domainChanges} />
      {item.status === 'new' || item.status === 'object-disappeared' ? (
        <label className="check">
          <input
            type="checkbox"
            disabled={!canDecide}
            checked={!!checked['']}
            onChange={() => toggle('')}
          />
          <span className="badge badge-warn">
            {item.status === 'new' ? t('reviewStatusNew') : t('reviewStatusGone')}
          </span>
          {item.status === 'new' ? t('reviewRetainObject') : t('reviewRemoveObject')}
        </label>
      ) : (
        <ul className="list-plain stack stack-tight">
          {item.fields.map((f) => (
            <li key={f.name}>
              <label className="check">
                <input
                  type="checkbox"
                  disabled={!canDecide}
                  checked={!!checked[f.name]}
                  onChange={() => toggle(f.name)}
                />
                <span className="badge badge-muted">{t(`reviewChange_${f.change}`)}</span>
                <span className="mono">{f.name}</span>
                <span className="muted small">{f.type}</span>
                <em className="small">→ {actionLabel(f.change)}</em>
              </label>
              {f.lost_enrichment.length > 0 ? (
                <div className="muted small raw-changes-lost">
                  {t('reviewLostEnrichment', { keys: f.lost_enrichment.join(', ') })}
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {canDecide ? (
        <div className="row">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={chosen === 0 || apply.isPending}
            onClick={() => apply.mutate()}
          >
            {t('rawChangesApply')}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={chosen === 0}
            onClick={() => setChecked({})}
          >
            {t('reviewAbandon')}
          </button>
        </div>
      ) : (
        <p className="muted small">{t('rawChangesReadonly')}</p>
      )}
    </div>
  )
}
