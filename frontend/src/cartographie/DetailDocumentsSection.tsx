import { useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CartoRef } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Les documents de détail d'un objet sur sa fiche : BPMN d'un processus métier, DMN d'une
// décision, séquences d'une interaction. Gael (02/12/2026) : « il faut aussi que l'on
// puisse associer DES diagrammes de séquence ; c'est valable aussi pour les processus, il
// faut qu'ils puissent associer plusieurs BPMN ».
//
// Le serveur gardait déjà plusieurs documents par objet (chaque document porte son
// `detail_of`, la fiche en reçoit la liste) : seul l'écran bloquait. Le bouton « Créer »
// disparaissait au premier document, et rien ne permettait d'en rattacher un existant.
// Désormais la section liste tous les documents, propose toujours « + Nouveau » et
// « Rattacher un existant… ». Rattacher un document qui en détaille déjà un autre le
// déplace (un document ne détaille qu'un objet) : la liste le signale avant.

/** La description d'un document à côté de son nom, dans les listes de l'onglet « Références ».
 *  Texte brut, jamais interprété (ticket 10c96fa1) ; coupé sur deux lignes, le texte complet
 *  au survol. Rien du tout quand elle est vide. */
export function DocumentDescription({ text }: { text?: string }) {
  return text ? (
    <span className="carto-model-uses-description" title={text}>
      {text}
    </span>
  ) : null
}

export interface DetailDocument {
  key: string
  name: string
  detail_of: { key: string; ref: CartoRef; name: string | null } | null
}

export interface DetailKind {
  /** Titre de la section (« Détail BPMN »…). */
  title: string
  /** Aucun document, en lecture seule. */
  none: string
  queryKey: string
  /** L'espace et la branche que lit `list` : ils font partie de la clé de cache. */
  scope: readonly [spaceId: string, branchId: string]
  list: () => Promise<DetailDocument[]>
  attach: (key: string, detailOf: string) => Promise<unknown>
  pathOf: (key: string) => string
  /** Clés de requêtes relues après un rattachement. */
  invalidated: string[]
  /** La fenêtre de création, rattachée à l'objet ; `taken` : clés déjà prises. */
  renderNew: (taken: Set<string>, onClose: () => void) => ReactNode
}

export function DetailDocumentsSection({
  kind,
  objectRef,
  attached,
  descriptions,
  readOnly,
}: {
  kind: DetailKind
  objectRef: string
  /** Les clés des documents qui détaillent l'objet (fiche de l'objet). */
  attached: string[]
  /** Leur description par clé, quand elle n'est pas vide (ticket 000d3a27). */
  descriptions?: Record<string, string>
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [mode, setMode] = useState<'idle' | 'new' | 'attach'>('idle')
  const [picked, setPicked] = useState('')
  // Ticket 8e1892c7 : l'espace et la branche dans la clé. Sans eux, changer de branche
  // (simple changement d'état, la fiche n'est pas remontée) servait la liste de l'ancienne.
  // `kind.queryKey` en tête garde l'invalidation par préfixe ; le suffixe la distingue de
  // la liste de l'onglet, rangée sous `[queryKey, espace, branche]` dans une autre forme.
  const all = useQuery({ queryKey: [kind.queryKey, ...kind.scope, 'detail-section'], queryFn: kind.list })
  const docs = all.data ?? []
  const nameOf = (key: string) => docs.find((d) => d.key === key)?.name || key
  const candidates = docs.filter((d) => !attached.includes(d.key))
  const attach = useMutation({
    mutationFn: () => kind.attach(picked, objectRef),
    onSuccess: async () => {
      await Promise.all(
        [...kind.invalidated, kind.queryKey].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
      setMode('idle')
      setPicked('')
    },
  })
  // Un objet verrouillé se détaille comme un autre : Gael (13/12/2026) : « le verrouillage
  // de l'objet ne sert qu'à empêcher de modifier l'objet, pas à empêcher de le
  // référencer » (la règle du 06/12, ticket fb3e6ee5, qui grisait ces boutons est levée).
  return (
    <section className="panel carto-section" aria-label={kind.title}>
      <h2 className="carto-detail-title">
        {kind.title} {attached.length > 0 ? <span className="muted small">{`· ${attached.length}`}</span> : null}
      </h2>
      {attached.length > 0 ? (
        <ul className="carto-model-uses">
          {attached.map((key) => (
            <li key={key}>
              <Link to={kind.pathOf(key)} className="link-strong">
                {nameOf(key)}
              </Link>{' '}
              <span className="mono muted small">{key}</span>
              <DocumentDescription text={descriptions?.[key]} />
            </li>
          ))}
        </ul>
      ) : readOnly ? (
        <p className="muted small">{kind.none}</p>
      ) : null}
      {!readOnly && mode === 'idle' ? (
        <div className="row">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => setMode('new')}
          >
            {t('cartoDetailNew')}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setMode('attach')}
          >
            {t('cartoDetailAttachExisting')}
          </button>
        </div>
      ) : null}
      {mode === 'attach' ? (
        <div className="stack">
          {candidates.length === 0 && !all.isPending ? (
            <p className="muted small">{t('cartoDetailNoneLeft')}</p>
          ) : (
            <select
              className="select"
              aria-label={t('cartoDetailAttachChoice')}
              value={picked}
              onChange={(e) => setPicked(e.target.value)}
            >
              <option value="">{t('cartoDetailAttachChoose')}</option>
              {candidates.map((d) => (
                <option key={d.key} value={d.key}>
                  {`${d.name || d.key} (${d.key})${
                    d.detail_of ? ` — ${t('cartoDetailAttachedElsewhere', { name: d.detail_of.name || d.detail_of.key })}` : ''
                  }`}
                </option>
              ))}
            </select>
          )}
          {picked && docs.find((d) => d.key === picked)?.detail_of ? (
            <p className="carto-model-warn small" role="note">
              {t('cartoDetailAttachMoves')}
            </p>
          ) : null}
          <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => setMode('idle')}>
              {t('cancelEdit')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-sm btn-primary"
              busy={attach.isPending}
              busyText={t('cartoAttachBusy')}
              disabled={!picked}
              onClick={() => attach.mutate()}
            >
              {t('cartoProcessAttachConfirm')}
            </BusyButton>
          </div>
        </div>
      ) : null}
      {mode === 'new' ? kind.renderNew(new Set(docs.map((d) => d.key)), () => setMode('idle')) : null}
    </section>
  )
}
