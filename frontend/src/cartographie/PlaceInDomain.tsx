import { type ReactNode, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoDomainMemberType } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { useLabelSlug } from '../components/LabelSlugFields'
import { DialogFoot, DialogForm } from '../documentation/dialogs'
import { errorMessages } from '../errors'
import { UPDATE, diagramKind, useKindRights } from '../kindRights'
import { asciiLower } from '../slug'
import { NO_DOMAIN, NewDomainFields, domainTabPath, useCartoDomains, useDomainsRefresh } from './CartoDomains'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Ranger un modèle, une séquence, un processus BPMN ou une décision DMN dans un domaine
// (ticket 6de133fd, epic f2143af8). Gael, 13/12/2026 : un seul domaine par élément, choisi
// et changeable, comme le domaine d'un contrat. Une fenêtre commune, ouverte depuis le menu
// « … » d'une vignette (à côté de « Ajouter dans un thème ») et depuis la pastille de
// l'écran de l'élément. Le choix est unique (boutons radio), contrairement aux thèmes où un
// élément va dans plusieurs.

/** Un élément qui se range : son genre et son identité (slug d'un modèle, CLÉ sinon). */
export interface DomainMember {
  type: CartoDomainMemberType
  id: string
}

export function PlaceInDomainDialog({
  spaceId,
  branchId,
  member,
  title,
  current,
  onClose,
}: {
  spaceId: string
  branchId: string
  member: DomainMember
  /** Le nom de l'élément, tel que son écran le montre. */
  title: string
  /** Son domaine actuel (slug) ; null : sans domaine. */
  current: string | null
  onClose: () => void
}) {
  const { t } = useTranslation()
  const refresh = useDomainsRefresh()
  const list = useCartoDomains(spaceId, branchId)
  const domains = list.data?.domains ?? []
  // Un domaine inconnu de la liste (fichier retiré) vaut « sans domaine », comme sur les onglets.
  const placed = current && domains.some((d) => d.slug === current) ? current : null
  const [chosen, setChosen] = useState<string | null | undefined>(undefined)
  const selected = chosen === undefined ? placed : chosen
  const [text, setText] = useState('')
  // null : la fenêtre décide — sans aucun domaine, elle s'ouvre sur la création.
  const [creating, setCreating] = useState<boolean | null>(null)
  const names = useLabelSlug()
  const [description, setDescription] = useState('')
  const empty = list.isSuccess && domains.length === 0
  const showCreate = creating ?? empty

  const place = useMutation({
    mutationFn: () => api.placeInCartoDomain(spaceId, branchId, member.type, member.id, selected),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  // « + Nouveau domaine » crée le domaine et y range l'élément d'un coup (critère 4). Si le
  // rangement est refusé, le domaine existe : la liste le montre, choisi, avec le refus.
  const create = useMutation({
    mutationFn: async () => {
      const domain = await api.createCartoDomain(spaceId, branchId, {
        slug: names.finalSlug,
        label: names.label.trim(),
        description: description.trim(),
      })
      try {
        await api.placeInCartoDomain(spaceId, branchId, member.type, member.id, domain.slug)
      } catch (error) {
        await refresh()
        setCreating(false)
        setChosen(domain.slug)
        throw error
      }
      return domain
    },
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })

  const dialogTitle = t('cartoDomainPlaceTitle', { title })
  if (showCreate) {
    const leave = empty ? onClose : () => setCreating(false)
    return (
      <DialogForm title={dialogTitle} onClose={leave} onSubmit={() => create.mutate()}>
        <p className={empty ? 'info-note' : 'muted small'}>{t(empty ? 'cartoDomainPlaceNoDomain' : 'cartoDomainPlaceNewIntro', { title })}</p>
        <NewDomainFields names={names} description={description} onDescription={setDescription} />
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <DialogFoot
          busy={create.isPending}
          busyText={t('cartoDomainCreating')}
          submitText={t('cartoDomainPlaceCreate')}
          disabled={!names.label.trim() || !names.finalSlug}
          onClose={leave}
        />
      </DialogForm>
    )
  }

  const words = asciiLower(text).split(/\s+/).filter(Boolean)
  const shown = domains.filter((d) => {
    const haystack = asciiLower(`${d.label} ${d.description} ${d.slug}`)
    return words.every((word) => haystack.includes(word))
  })
  const changed = selected !== placed
  return (
    <DialogForm title={dialogTitle} onClose={onClose} onSubmit={() => place.mutate()}>
      <div className="row theme-pick-bar">
        <input
          type="search"
          className="input"
          aria-label={t('cartoDomainPlaceSearch')}
          placeholder={t('cartoDomainPlaceSearch')}
          value={text}
          onChange={(e) => setText(e.target.value)}
          // Entrée dans la recherche ne valide pas : on valide par le bouton.
          onKeyDown={(e) => {
            if (e.key === 'Enter') e.preventDefault()
          }}
          autoFocus
        />
        <button
          type="button"
          className="btn"
          onClick={() => {
            create.reset()
            setCreating(true)
          }}
        >
          {t('cartoDomainNew')}
        </button>
      </div>
      <div className="theme-pick-list" role="radiogroup" aria-label={t('cartoDomainPlaceList')} aria-busy={list.isFetching}>
        {list.isLoading ? <p className="muted">{t('loading')}</p> : null}
        <ul className="theme-add-list">
          <li>
            <label className="theme-add-row">
              <input type="radio" name="carto-domain-place" checked={selected === null} onChange={() => setChosen(null)} />
              <span className="theme-add-title">{t('cartoDomainPlaceNone')}</span>
            </label>
          </li>
          {shown.map((d) => (
            <li key={d.slug}>
              <label className="theme-add-row" title={d.description || undefined}>
                <input type="radio" name="carto-domain-place" checked={selected === d.slug} onChange={() => setChosen(d.slug)} />
                <span className="theme-add-title">{d.label}</span>
                <span className="mono muted small theme-add-id">{d.slug}</span>
                {d.slug === placed ? <span className="badge badge-muted">{t('cartoDomainPlaceCurrent')}</span> : null}
              </label>
            </li>
          ))}
        </ul>
        {list.isSuccess && words.length > 0 && shown.length === 0 ? <p className="empty-note">{t('cartoDomainPlaceNoMatch')}</p> : null}
      </div>
      <ErrorList messages={[list.error, create.error, place.error].flatMap((error) => (error ? errorMessages(t, error) : []))} />
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t(changed ? 'cancelEdit' : 'close')}
        </button>
        <BusyButton type="submit" className="btn btn-primary" busy={place.isPending} busyText={t('cartoDomainPlaceBusy')} disabled={!changed}>
          {t('cartoDomainPlaceSubmit')}
        </BusyButton>
      </div>
    </DialogForm>
  )
}

export interface PlaceInDomain {
  /** Ouvre la fenêtre sur un élément. */
  open: (member: DomainMember, title: string, current: string | null) => void
  /** La fenêtre quand elle est ouverte ; à rendre une fois, n'importe où dans l'écran. */
  dialog: ReactNode
}

/** « Ranger dans un domaine… » pour un écran : rendue hors de l'arbre (au bout du document),
 * comme « Ajouter dans un thème », pour qu'un pied de vignette ne la contraigne pas. */
export function usePlaceInDomain(spaceId: string, branchId: string): PlaceInDomain {
  const [target, setTarget] = useState<{ member: DomainMember; title: string; current: string | null } | null>(null)
  return {
    open: (member, title, current) => setTarget({ member: { type: member.type, id: member.id }, title, current }),
    dialog: target
      ? createPortal(
          <PlaceInDomainDialog
            spaceId={spaceId}
            branchId={branchId}
            member={target.member}
            title={target.title}
            current={target.current}
            onClose={() => setTarget(null)}
          />,
          document.body,
        )
      : null,
  }
}

/**
 * Le droit de ranger un élément de ce genre : le serveur demande `cartographie:write` ET le
 * droit de modifier le genre de diagramme (enabler c3d55735). Les écrans d'un élément ne
 * calculent que le second (`canWrite`) : sans `cartographie:write`, un réglage par genre ne
 * suffit pas à ranger.
 */
export function useCanPlace(spaceId: string, diagram: string): boolean {
  const capable = useSpaceCapabilities(spaceId).can('cartographie:write')
  const can = useKindRights(spaceId)
  return capable && can(diagramKind(diagram), UPDATE)
}

// La liste de chaque genre porte le domaine de ses éléments (les fiches seules, non) : la
// pastille la lit avec la clé de l'onglet, même cache, déjà chargé quand on vient de la liste.
const LISTS: Record<CartoDomainMemberType, string> = {
  carto_modele: 'carto-models',
  sequence: 'carto-sequences',
  processus: 'carto-processes',
  decision: 'carto-decisions',
}

async function readMembers(spaceId: string, branchId: string, type: CartoDomainMemberType) {
  if (type === 'carto_modele') return api.listCartoModels(spaceId, branchId)
  if (type === 'sequence') return api.listCartoSequences(spaceId, branchId)
  if (type === 'processus') return api.listCartoProcesses(spaceId, branchId)
  return api.listCartoDecisions(spaceId, branchId)
}

type AnyList = { models?: { slug: string; domain?: string | null }[] } & {
  sequences?: { key: string; domain?: string | null }[]
  processes?: { key: string; domain?: string | null }[]
  decisions?: { key: string; domain?: string | null }[]
}

function domainIn(data: AnyList | undefined, member: DomainMember): string | null | undefined {
  if (!data) return undefined
  const found =
    member.type === 'carto_modele'
      ? data.models?.find((m) => m.slug === member.id)
      : (member.type === 'sequence' ? data.sequences : member.type === 'processus' ? data.processes : data.decisions)?.find(
          (x) => x.key === member.id,
        )
  return found ? (found.domain ?? null) : undefined
}

/**
 * La pastille du domaine près du titre d'un modèle, d'une séquence, d'un processus ou d'une
 * décision (ticket 6de133fd) : « Domaine : Ventes » ou « Sans domaine ». Avec le droit de
 * ranger, elle ouvre la fenêtre de choix ; sinon elle se lit sans se changer (critère 6).
 */
/** Le domaine où l'élément est rangé : son slug, null hors domaine, undefined tant que la
 * liste n'est pas lue. La même requête que la pastille : un seul appel pour les deux. */
export function useMemberDomain(spaceId: string, branchId: string, member: DomainMember): string | null | undefined {
  const items = useQuery({
    queryKey: [LISTS[member.type], spaceId, branchId],
    queryFn: () => readMembers(spaceId, branchId, member.type),
  })
  return domainIn(items.data as AnyList | undefined, member)
}

/** Le retour d'une page vers son onglet (Gael, 18/12/2026 : le retour d'un modèle rangé
 * dans un domaine menait à la racine des modèles) : le domaine où l'élément est rangé. Hors
 * domaine, « Sans domaine », où il se trouve (Gael, 19/12/2026) ; la racine seulement tant
 * que rien n'est lu, ou quand l'espace n'a aucun domaine (l'onglet n'a alors pas de groupes). */
export function useDomainBackPath(spaceId: string, branchId: string, member: DomainMember, tabPath: string): string {
  const slug = useMemberDomain(spaceId, branchId, member)
  const domains = useCartoDomains(spaceId, branchId)
  if (slug) return domainTabPath(tabPath, slug)
  if (slug === null && (domains.data?.domains?.length ?? 0) > 0) return domainTabPath(tabPath, NO_DOMAIN)
  return tabPath
}

export function DomainChip({
  spaceId,
  branchId,
  member,
  title,
  canPlace,
}: {
  spaceId: string
  branchId: string
  member: DomainMember
  title: string
  canPlace: boolean
}) {
  const { t } = useTranslation()
  const slug = useMemberDomain(spaceId, branchId, member)
  const domains = useCartoDomains(spaceId, branchId)
  const placing = usePlaceInDomain(spaceId, branchId)
  if (slug === undefined || !domains.isSuccess) return null
  const domain = slug ? (domains.data.domains ?? []).find((d) => d.slug === slug) : undefined
  const text = domain ? t('cartoDomainChip', { label: domain.label }) : t('cartoDomainNone')
  if (!canPlace) return <span className="carto-prop-chip carto-domain-chip">{text}</span>
  return (
    <>
      <button
        type="button"
        className="carto-prop-chip carto-domain-chip carto-domain-chip-button"
        title={t('cartoDomainChipChange')}
        onClick={() => placing.open(member, title, domain ? domain.slug : null)}
      >
        {text}
      </button>
      {placing.dialog}
    </>
  )
}
