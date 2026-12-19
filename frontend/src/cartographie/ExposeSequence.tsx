import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoDomain } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { CREATE, DIAGRAM_SEQUENCE, UPDATE, diagramKind, useKindRights } from '../kindRights'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { asciiLower } from '../slug'
import { useCartoDomains } from './CartoDomains'
import type { DomainTarget } from './CartoDomains'
import { Dialog } from './DialogParts'
import { detailChoices } from './detailStandards'
import { ImportSequenceDialog } from './SequenceDialogs'
import type { RawSequenceRef } from './SequenceDialogs'
import { SEQUENCES_TAB_PATH, cartoSequencePath } from './SequencesTab'

// « Exposer dans la carto » (Gael, 19/12/2026) : depuis l'écran d'un diagramme de séquence
// collecté, en faire une séquence de la cartographie. Deux temps : choisir le domaine où la
// ranger, puis la fenêtre d'import « depuis raw » (`ImportSequenceDialog`), chargée d'emblée
// avec ce diagramme : nom, clé et objet détaillé. Aucun chemin nouveau côté serveur :
// l'import note l'origine (source, chemin de la copie) dans l'annexe, et c'est elle qui
// donne les badges « Exposé · <clé> » de l'écran du diagramme, comme pour un contrat.
// Le domaine est obligatoire (Gael, 19/12/2026) : pas de choix « Sans domaine ».
//
// Droits, comme « + Nouveau » dans un domaine de l'écran Séquences : créer une séquence
// et la ranger (modifier ce genre de diagramme, `cartographie:write`), sur une branche
// modifiable. Sans droit, le bouton est absent (décision de Gael : un bouton sans droit
// reste masqué) ; les badges restent visibles.

/** Au-delà, la liste des domaines se filtre. */
const DOMAIN_FILTER_FROM = 8

function useSequenceExposeRights(spaceId: string, branchId: string) {
  const space = useSpaceCapabilities(spaceId)
  const can = useKindRights(spaceId)
  const kind = diagramKind(DIAGRAM_SEQUENCE)
  const allowed = space.can('cartographie:write') && can(kind, CREATE) && can(kind, UPDATE)
  // La branche publiée se lit seulement : la liste des objets le dit (`readonly`), comme à
  // l'écran Cartographie. Elle sert aussi aux objets que la séquence peut détailler.
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: allowed,
    staleTime: 30_000,
  })
  return { allowed: allowed && objects.data !== undefined && !objects.data.readonly, objects: objects.data?.objects ?? [] }
}

function DomainPickDialog({
  spaceId,
  branchId,
  onPick,
  onClose,
}: {
  spaceId: string
  branchId: string
  onPick: (domain: DomainTarget) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const domains = useCartoDomains(spaceId, branchId)
  const all = [...(domains.data?.domains ?? [])].sort((a, b) => a.label.localeCompare(b.label))
  const needle = asciiLower(search.trim())
  const shown = needle ? all.filter((d: CartoDomain) => asciiLower(`${d.label}\n${d.description}`).includes(needle)) : all
  return (
    <Dialog title={t('cartoExposeDomainTitle')} onClose={onClose}>
      <ErrorList messages={domains.error ? errorMessages(t, domains.error) : []} />
      {domains.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {domains.data && all.length === 0 ? (
        <p className="empty-note" role="status">
          {t('cartoExposeNoDomain')} <Link to={SEQUENCES_TAB_PATH}>{t('cartoExposeOpenSequences')}</Link>
        </p>
      ) : null}
      {all.length > 0 ? (
        <>
          <p className="muted small">{t('cartoExposeDomainHint')}</p>
          {all.length > DOMAIN_FILTER_FROM ? (
            <input
              type="search"
              className="input"
              aria-label={t('cartoExposeDomainSearch')}
              placeholder={t('cartoExposeDomainSearch')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          ) : null}
          {shown.length === 0 ? (
            <p className="muted small">{t('cartoExposeDomainNoMatch')}</p>
          ) : (
            <ul className="carto-pick-list" role="listbox" aria-label={t('cartoExposeDomainTitle')}>
              {shown.map((d) => (
                <li key={d.slug}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={false}
                    className="carto-pick"
                    onClick={() => onPick({ slug: d.slug, label: d.label })}
                  >
                    <span className="stack-tight">
                      <strong>{d.label}</strong>
                      {d.description ? <span className="muted small">{d.description}</span> : null}
                    </span>
                    <span className="carto-chips">
                      <span className="carto-prop-chip">{t('cartoSequencesCount', { count: d.counts.sequence ?? 0 })}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : null}
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t('cancelEdit')}
        </button>
      </div>
    </Dialog>
  )
}

/**
 * Le bouton « Exposer dans la carto » d'un diagramme de séquence collecté, et les séquences
 * de la cartographie déjà importées depuis ce diagramme.
 */
export function ExposeSequenceInCarto({
  spaceId,
  branchId,
  diagram,
}: {
  spaceId: string
  branchId: string
  diagram: RawSequenceRef
}) {
  const { t } = useTranslation()
  const rights = useSequenceExposeRights(spaceId, branchId)
  const [step, setStep] = useState<'domain' | 'import' | null>(null)
  const [domain, setDomain] = useState<DomainTarget | null>(null)
  const sequences = useQuery({
    queryKey: ['carto-sequences', spaceId, branchId],
    queryFn: () => api.listCartoSequences(spaceId, branchId),
    staleTime: 30_000,
    retry: false,
  })
  const all = sequences.data?.sequences ?? []
  const exposed = all.filter((s) => s.origin?.source === diagram.source && s.origin?.path === diagram.path)
  const close = () => {
    setStep(null)
    setDomain(null)
  }
  // Comme un contrat collecté (Gael, 04/12/2026 : « après l'ajout du contrat, j'ai encore
  // un bouton Exposer ») : un diagramme exposé ne propose plus le bouton.
  const offer = rights.allowed && sequences.isSuccess && exposed.length === 0
  if (!offer && exposed.length === 0) return null
  return (
    <div className="row exposure-panel">
      {exposed.map((s) => (
        <Link key={s.key} className="raw-badge raw-badge-exposed" to={cartoSequencePath(s.key)} title={s.name}>
          {t('exposedBadge', { key: s.key })}
        </Link>
      ))}
      {offer ? (
        <button type="button" className="btn btn-sm" onClick={() => setStep('domain')}>
          {t('cartoExposeButton')}
        </button>
      ) : null}
      {step === 'domain' ? (
        <DomainPickDialog
          spaceId={spaceId}
          branchId={branchId}
          onClose={close}
          onPick={(d) => {
            setDomain(d)
            setStep('import')
          }}
        />
      ) : null}
      {step === 'import' && domain ? (
        <ImportSequenceDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={detailChoices(rights.objects, 'sequence')}
          taken={new Set(all.map((s) => s.key))}
          domain={domain}
          exposing={diagram}
          onClose={close}
        />
      ) : null}
    </div>
  )
}
