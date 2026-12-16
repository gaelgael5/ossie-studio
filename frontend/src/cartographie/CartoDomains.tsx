import { Fragment, type ReactNode, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoDomain, CartoDomainMemberType, ThemeProblem } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { DialogFoot, DialogForm } from '../documentation/dialogs'
import { showToast } from '../components/Toast'
import { asciiLower } from '../slug'

// Domaines de la cartographie (epic f2143af8, ticket c3980ec3). Gael, 13/12/2026 : « Pour
// les Modèles, les séquences, les BPMN et les DMN, je veux pouvoir les regrouper par
// Domaine, comme pour les contrats ». Décisions du même jour : une liste de domaines
// propre à la cartographie (ni ceux des contrats ni ceux des modèles de données), la
// présentation de l'écran Contrats (`contrats/ContratsPage.tsx`), un seul domaine par
// élément. Les quatre onglets partagent cette pièce plutôt que quatre copies : chacun garde
// sa barre de filtres et ses vignettes, la pièce décide seulement où elles se rangent.

/** Le paramètre d'adresse du domaine ouvert dans un onglet. Écarté : un segment de chemin
 * (`/cartographie/modeles/domaines/<slug>`, comme `/contrats/domaines/<slug>`) : il se
 * confond avec l'adresse d'un modèle (`/cartographie/modeles/<slug>`, un modèle peut
 * s'appeler `domaines`), et les liens profonds vers un élément ne doivent pas changer. */
export const DOMAIN_PARAM = 'domaine'
/** « Sans domaine » ouvert : `-` n'est jamais le slug d'un domaine (le serveur le garantit,
 * c'est aussi le segment de `/domaines/-/rattachement`). */
export const NO_DOMAIN = '-'

export const CARTO_DOMAINS_QUERY = 'carto-domains'

/** Le domaine où créer un élément depuis un domaine ouvert. */
export interface DomainTarget {
  slug: string
  label: string
}

export function domainTabPath(tabPath: string, slug: string): string {
  return `${tabPath}?${new URLSearchParams({ [DOMAIN_PARAM]: slug }).toString()}`
}

/** Le domaine ouvert dans l'onglet (`-` : « Sans domaine ») ; null à la racine. */
export function useOpenDomain(): string | null {
  const [params] = useSearchParams()
  return params.get(DOMAIN_PARAM) || null
}

export function useCartoDomains(spaceId: string, branchId: string, enabled = true) {
  return useQuery({
    queryKey: [CARTO_DOMAINS_QUERY, spaceId, branchId],
    queryFn: () => api.listCartoDomains(spaceId, branchId),
    enabled,
  })
}

// Un rangement change le domaine d'un élément dans sa liste et le nombre de membres des
// domaines : les quatre listes se relisent, la carte change de domaine sans recharger
// (ticket 6de133fd).
const REFRESHED = [
  CARTO_DOMAINS_QUERY,
  'carto-models',
  'carto-sequences',
  'carto-processes',
  'carto-decisions',
  'draft',
  'draftChanges',
]

export function useDomainsRefresh(): () => Promise<unknown> {
  const queryClient = useQueryClient()
  return () => Promise.all(REFRESHED.map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
}

/**
 * Range un élément tout juste créé dans le domaine ouvert (« + Nouveau » dans un domaine,
 * ticket c3980ec3 : « crée l'élément directement dans ce domaine »). Le serveur crée puis
 * range en deux écritures : si le rangement est refusé, l'élément existe déjà. La fenêtre
 * ne reste donc pas ouverte sur un refus (renvoyer la création heurterait « clé déjà
 * prise ») : l'élément s'ouvre comme d'habitude, sans domaine, et un message dit pourquoi.
 */
export function usePlaceCreated(spaceId: string, branchId: string) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  return async (type: CartoDomainMemberType, id: string, title: string, domain: DomainTarget | null | undefined) => {
    if (!domain) return
    try {
      await api.placeInCartoDomain(spaceId, branchId, type, id, domain.slug)
    } catch (error) {
      showToast(t('cartoDomainPlaceAfterCreateFailed', { title, domain: domain.label, reason: errorMessages(t, error).join(' ') }))
    }
    await queryClient.invalidateQueries({ queryKey: [CARTO_DOMAINS_QUERY] })
  }
}

/** La note des fenêtres de création ouvertes depuis un domaine. */
export function CreatedInDomainNote({ domain }: { domain: DomainTarget | null | undefined }) {
  const { t } = useTranslation()
  return domain ? <p className="muted small">{t('cartoDomainCreateIn', { domain: domain.label })}</p> : null
}

interface DomainGroupsProps<T> {
  spaceId: string
  branchId: string
  /** La sorte de l'onglet : seuls les problèmes de domaine de cette sorte s'y affichent. */
  memberType: CartoDomainMemberType
  /** L'adresse de l'onglet (racine des domaines) et son nom, pour le fil d'Ariane. */
  tabPath: string
  tabLabel: string
  /** Tous les éléments de l'onglet, avant filtre. */
  items: T[]
  keyOf: (item: T) => string
  domainOf: (item: T) => string | null | undefined
  /** Le filtre texte de l'onglet, déjà normalisé (`asciiLower`), et son test. */
  needle: string
  matchText: (item: T) => boolean
  /** Les autres filtres de l'onglet (rattachement, piscine, « contient l'objet »…). */
  othersFiltering: boolean
  matchOthers: (item: T) => boolean
  /** L'ordre de l'onglet (le tri des modèles, le nom ailleurs). */
  compare: (a: T, b: T) => number
  renderCard: (item: T) => ReactNode
  /** La vignette « + Nouveau … » de l'onglet ; null sans le droit de créer. */
  addCard: ReactNode
  /** Ranger ce genre (créer dans un domaine en dépend). */
  canPlace: boolean
  /** Créer, renommer, supprimer un domaine. */
  canManage: boolean
  countText: (count: number) => string
  noneText: string
  emptyText: string
  gridClassName: string
  /** La barre de filtres de l'onglet, sous l'en-tête d'un domaine ouvert. */
  filters: ReactNode
}

/**
 * Les éléments d'un onglet rangés par domaine, comme l'écran Contrats (Gael, 13/12/2026) :
 * - racine sans filtre : une vignette par domaine (nombre d'éléments de l'onglet), « Sans
 *   domaine » s'il en reste, « + Nouveau domaine » ;
 * - racine filtrée : l'arbre domaine › éléments, seuls les domaines concernés ;
 * - domaine ouvert : ses éléments et « + Nouveau … », qui y crée.
 * Sans aucun domaine dans l'espace, l'onglet reste tel qu'avant, plus « + Nouveau domaine »
 * (critère 5 : personne n'est obligé de ranger).
 */
export function DomainGroups<T>(props: DomainGroupsProps<T>) {
  const { spaceId, branchId, memberType, tabPath, items, keyOf, domainOf, needle, matchText, othersFiltering, matchOthers, compare } = props
  const { renderCard, addCard, canPlace, canManage, countText, noneText, emptyText, gridClassName, filters } = props
  const { t } = useTranslation()
  const navigate = useNavigate()
  const open = useOpenDomain()
  const list = useCartoDomains(spaceId, branchId)
  const [dialog, setDialog] = useState<'new' | 'edit' | 'delete' | null>(null)
  const domains = list.data?.domains ?? []
  const known = new Set(domains.map((d) => d.slug))
  // Un élément rangé dans un domaine disparu (fichier retiré à la main) se montre sans domaine.
  const placed = (item: T): string | null => {
    const slug = domainOf(item)
    return slug && known.has(slug) ? slug : null
  }
  const passes = (item: T) => matchText(item) && matchOthers(item)
  const filtering = needle !== '' || othersFiltering
  const sorted = (xs: T[]) => [...xs].sort(compare)
  const cards = (xs: T[]) => xs.map((item) => <Fragment key={keyOf(item)}>{renderCard(item)}</Fragment>)
  const newDomainCard = canManage ? (
    <button type="button" className="carto-card carto-card-add" onClick={() => setDialog('new')}>
      {t('cartoDomainNew')}
    </button>
  ) : null
  const dialogs = (
    <>
      {dialog === 'new' ? (
        <NewDomainDialog
          spaceId={spaceId}
          branchId={branchId}
          onClose={() => setDialog(null)}
          onCreated={(domain) => {
            setDialog(null)
            navigate(domainTabPath(tabPath, domain.slug))
          }}
        />
      ) : null}
    </>
  )
  // Rien n'est montré avant de savoir s'il y a des domaines : sinon la liste à plat
  // paraîtrait puis basculerait en vignettes de domaines.
  if (list.isPending) {
    return (
      <>
        {filters}
        <p className="muted">{t('loading')}</p>
      </>
    )
  }
  const errors = list.error ? errorMessages(t, list.error) : []

  if (open !== null) {
    const current = open === NO_DOMAIN ? null : (domains.find((d) => d.slug === open) ?? null)
    const label = open === NO_DOMAIN ? t('cartoDomainNone') : (current?.label ?? open)
    const inside = items.filter((item) => (open === NO_DOMAIN ? placed(item) === null : placed(item) === open))
    const shown = sorted(inside.filter(passes))
    // Dans un domaine, « + Nouveau … » crée puis range : il faut aussi le droit de ranger, et
    // un domaine qui existe. Dans « Sans domaine », il crée comme à la racine.
    const add = open === NO_DOMAIN ? addCard : canPlace && current ? addCard : null
    return (
      <>
        <section className="carto-domain-head stack stack-tight" aria-label={label}>
          <div className="breadcrumb">
            <Link to={tabPath}>{props.tabLabel}</Link> › {label}
          </div>
          <div className="row carto-domain-title">
            <h2>{label}</h2>
            {/* Renommer et supprimer depuis le domaine ouvert (ticket c3980ec3) ; en lecture
                seule, rien (critère 6). */}
            {current && canManage ? (
              <div className="row carto-domain-actions">
                <button type="button" className="btn btn-sm" onClick={() => setDialog('edit')}>
                  {t('cartoDomainEdit')}
                </button>
                <button type="button" className="btn btn-sm btn-danger" onClick={() => setDialog('delete')}>
                  {t('cartoDomainDelete')}
                </button>
              </div>
            ) : null}
          </div>
          {current?.description ? <p className="muted carto-domain-description">{current.description}</p> : null}
          {open !== NO_DOMAIN && list.isSuccess && !current ? <p className="empty-note">{t('cartoDomainMissing')}</p> : null}
        </section>
        <ErrorList messages={errors} />
        {filters}
        {filtering && inside.length > 0 && shown.length === 0 ? <p className="empty-note">{noneText}</p> : null}
        {inside.length === 0 && !add && current ? <p className="empty-note">{t('cartoDomainEmpty')}</p> : null}
        <div className={gridClassName}>
          {cards(shown)}
          {add}
        </div>
        {dialogs}
        {dialog === 'edit' && current ? (
          <EditDomainDialog spaceId={spaceId} branchId={branchId} domain={current} onClose={() => setDialog(null)} />
        ) : null}
        {dialog === 'delete' && current ? (
          <DeleteDomainDialog
            spaceId={spaceId}
            branchId={branchId}
            domain={current}
            onClose={() => setDialog(null)}
            onDeleted={() => {
              setDialog(null)
              navigate(tabPath)
            }}
          />
        ) : null}
      </>
    )
  }

  if (domains.length === 0) {
    // Aucun domaine : l'onglet d'avant, à l'identique, plus « + Nouveau domaine ».
    const shown = sorted(items.filter(passes))
    return (
      <>
        <ErrorList messages={errors} />
        {filters}
        {items.length > 0 && shown.length === 0 ? <p className="empty-note">{noneText}</p> : null}
        {items.length === 0 && !addCard ? <p className="empty-note">{emptyText}</p> : null}
        <div className={gridClassName}>
          {cards(shown)}
          {addCard}
          {newDomainCard}
        </div>
        {dialogs}
      </>
    )
  }

  // Chaque onglet ne montre que les problèmes de sa sorte : un membre « séquence » introuvable
  // n'a rien à faire sous Modèles. Les problèmes sans sorte (fichier illisible…) restent partout.
  const problems = (list.data?.problems ?? []).filter((p) => problemKind(p) === null || problemKind(p) === memberType)
  const unplaced = items.filter((item) => placed(item) === null)
  const problemList =
    problems.length > 0 ? (
      <ul className="carto-model-warn">
        {problems.map((p) => (
          <li key={`${p.path}-${p.code}-${JSON.stringify(p.args)}`}>
            {p.code === 'carto_domain_member_missing' ? (
              <MissingMember spaceId={spaceId} branchId={branchId} problem={p} domains={domains} canRemove={canPlace} />
            ) : (
              <>
                <span className="mono">{p.path}</span> — {translateError(t, { error: p.code, error_args: p.args })}
              </>
            )}
          </li>
        ))}
      </ul>
    ) : null

  if (filtering) {
    // Comme `ContratsPage` : un domaine paraît s'il a des éléments qui passent le filtre, ou si
    // son libellé correspond (alors ses éléments qui passent les autres filtres).
    const nodes = domains
      .map((d) => {
        const labelHit = needle !== '' && asciiLower(d.label).includes(needle)
        const its = sorted(items.filter((item) => placed(item) === d.slug && (labelHit ? matchOthers(item) : passes(item))))
        return { slug: d.slug, label: d.label, items: its, show: its.length > 0 || (labelHit && !othersFiltering) }
      })
      .filter((n) => n.show)
    const loose = sorted(unplaced.filter(passes))
    if (loose.length > 0) nodes.push({ slug: NO_DOMAIN, label: t('cartoDomainNone'), items: loose, show: true })
    return (
      <>
        <ErrorList messages={errors} />
        {problemList}
        {filters}
        {nodes.length === 0 ? (
          <p className="empty-note">{noneText}</p>
        ) : (
          <div className="stack contrats-tree">
            {nodes.map((n) => (
              <section key={n.slug} className="stack stack-tight" aria-label={n.label}>
                <h2 className="contrats-tree-domain">
                  <Link to={domainTabPath(tabPath, n.slug)}>{n.label}</Link>
                  <span className="muted small"> · {countText(n.items.length)}</span>
                </h2>
                {n.items.length > 0 ? <div className={gridClassName}>{cards(n.items)}</div> : null}
              </section>
            ))}
          </div>
        )}
        {dialogs}
      </>
    )
  }

  const count = (slug: string) => items.filter((item) => placed(item) === slug).length
  return (
    <>
      <ErrorList messages={errors} />
      {problemList}
      {filters}
      <div className="carto-grid carto-domain-grid">
        {domains.map((d) => (
          <DomainCard key={d.slug} tabPath={tabPath} slug={d.slug} label={d.label} description={d.description} foot={countText(count(d.slug))} />
        ))}
        {unplaced.length > 0 ? (
          <DomainCard tabPath={tabPath} slug={NO_DOMAIN} label={t('cartoDomainNone')} description="" foot={countText(unplaced.length)} />
        ) : null}
        {newDomainCard}
      </div>
      {dialogs}
    </>
  )
}

/** La sorte d'élément qu'un problème de domaine concerne, ou null s'il n'en concerne aucune. */
function problemKind(problem: ThemeProblem): CartoDomainMemberType | null {
  const type = problem.args.type
  return MEMBER_KINDS.find((kind) => kind === type) ?? null
}

const MEMBER_KINDS: CartoDomainMemberType[] = ['carto_modele', 'sequence', 'processus', 'decision']

/**
 * Un membre qu'un domaine cite et que la vue affichée ne trouve pas. Le message nomme le
 * domaine par son libellé et ne conclut pas à une suppression : l'élément peut exister dans
 * une autre branche ou dans un brouillon. Rien n'est retiré à la lecture ; le bouton est le
 * seul chemin, et il passe par la route de rattachement (domaine nul).
 */
function MissingMember({
  spaceId,
  branchId,
  problem,
  domains,
  canRemove,
}: {
  spaceId: string
  branchId: string
  problem: ThemeProblem
  domains: CartoDomain[]
  canRemove: boolean
}) {
  const { t } = useTranslation()
  const refresh = useDomainsRefresh()
  const kind = problemKind(problem)
  const slug = String(problem.args.slug ?? '')
  const id = String(problem.args.id ?? '')
  const remove = useMutation({
    mutationFn: () => api.placeInCartoDomain(spaceId, branchId, kind as CartoDomainMemberType, id, null),
    onSuccess: refresh,
  })
  return (
    <>
      {t('cartoDomainMemberGone', {
        domain: domains.find((d) => d.slug === slug)?.label ?? slug,
        kind: kind ? t(`cartoDomainKind_${kind}`) : String(problem.args.type ?? ''),
        id,
      })}
      {canRemove && kind ? (
        <>
          {' '}
          <button type="button" className="btn btn-sm" disabled={remove.isPending} onClick={() => remove.mutate()}>
            {t('cartoDomainMemberRemove')}
          </button>
        </>
      ) : null}
      {remove.error ? <ErrorList messages={errorMessages(t, remove.error)} /> : null}
    </>
  )
}

function DomainCard({ tabPath, slug, label, description, foot }: { tabPath: string; slug: string; label: string; description: string; foot: string }) {
  return (
    // `contrats-card` borne le lien de couverture à la vignette (voir `ContratsPage`).
    <article className="carto-card carto-card-link contrats-card">
      <Link to={domainTabPath(tabPath, slug)} className="carto-card-cover" aria-label={label} />
      <h2 className="carto-card-title contrats-card-title">{label}</h2>
      {slug !== NO_DOMAIN ? (
        <span className="contrats-card-key" title={slug}>
          {slug}
        </span>
      ) : null}
      {description ? <p className="carto-excerpt">{description}</p> : null}
      <span className="contrats-card-foot">{foot}</span>
    </article>
  )
}

/** Le libellé, le slug proposé (corrigeable, puis immuable) et la description d'un domaine. */
export function NewDomainFields({
  names,
  description,
  onDescription,
}: {
  names: ReturnType<typeof useLabelSlug>
  description: string
  onDescription: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <>
      <LabelSlugFields idPrefix="carto-domain-new" state={names} labelText={t('cartoDomainLabel')} slugText={t('cartoDomainSlug')} />
      <div className="field">
        <label className="field-label" htmlFor="carto-domain-new-description">
          {t('cartoDomainDescription')}
        </label>
        <textarea
          id="carto-domain-new-description"
          className="textarea"
          rows={3}
          value={description}
          onChange={(e) => onDescription(e.target.value)}
        />
      </div>
    </>
  )
}

/** « + Nouveau domaine » : un libellé (obligatoire), d'où vient le slug, et une description. */
export function NewDomainDialog({
  spaceId,
  branchId,
  onClose,
  onCreated,
}: {
  spaceId: string
  branchId: string
  onClose: () => void
  onCreated: (domain: CartoDomain) => void
}) {
  const { t } = useTranslation()
  const refresh = useDomainsRefresh()
  const names = useLabelSlug()
  const [description, setDescription] = useState('')
  const create = useMutation({
    mutationFn: () =>
      api.createCartoDomain(spaceId, branchId, { slug: names.finalSlug, label: names.label.trim(), description: description.trim() }),
    onSuccess: async (domain) => {
      await refresh()
      onCreated(domain)
    },
  })
  return (
    <DialogForm title={t('cartoDomainNewTitle')} onClose={onClose} onSubmit={() => create.mutate()}>
      <NewDomainFields names={names} description={description} onDescription={setDescription} />
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <DialogFoot
        busy={create.isPending}
        busyText={t('cartoDomainCreating')}
        submitText={t('cartoDomainCreate')}
        disabled={!names.label.trim() || !names.finalSlug}
        onClose={onClose}
      />
    </DialogForm>
  )
}

/** Renommer : le libellé et la description ; le slug ne change pas (enabler c3d55735). */
function EditDomainDialog({ spaceId, branchId, domain, onClose }: { spaceId: string; branchId: string; domain: CartoDomain; onClose: () => void }) {
  const { t } = useTranslation()
  const refresh = useDomainsRefresh()
  const [label, setLabel] = useState(domain.label)
  const [description, setDescription] = useState(domain.description)
  const save = useMutation({
    mutationFn: () => api.updateCartoDomain(spaceId, branchId, domain.slug, { label: label.trim(), description: description.trim() }),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  return (
    <DialogForm title={t('cartoDomainEditTitle', { label: domain.label })} onClose={onClose} onSubmit={() => save.mutate()}>
      <div className="field">
        <label className="field-label" htmlFor="carto-domain-edit-label">
          {t('cartoDomainLabel')}
        </label>
        <input id="carto-domain-edit-label" className="input" value={label} onChange={(e) => setLabel(e.target.value)} autoFocus />
        <span className="field-hint">{t('cartoDomainSlugKept', { slug: domain.slug })}</span>
      </div>
      <div className="field">
        <label className="field-label" htmlFor="carto-domain-edit-description">
          {t('cartoDomainDescription')}
        </label>
        <textarea
          id="carto-domain-edit-description"
          className="textarea"
          rows={3}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </div>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <DialogFoot busy={save.isPending} busyText={t('cartoDomainSaving')} submitText={t('cartoDomainSave')} disabled={!label.trim()} onClose={onClose} />
    </DialogForm>
  )
}

/** Supprimer un domaine : ses éléments redeviennent « sans domaine », aucun n'est supprimé.
 * Le nombre dit vaut pour les quatre genres : supprimer depuis l'onglet Modèles sort aussi
 * du domaine ses séquences, processus et décisions. */
function DeleteDomainDialog({
  spaceId,
  branchId,
  domain,
  onClose,
  onDeleted,
}: {
  spaceId: string
  branchId: string
  domain: CartoDomain
  onClose: () => void
  onDeleted: () => void
}) {
  const { t } = useTranslation()
  const refresh = useDomainsRefresh()
  const members = Object.values(domain.counts ?? {}).reduce((sum, n) => sum + n, 0)
  const remove = useMutation({
    mutationFn: () => api.deleteCartoDomain(spaceId, branchId, domain.slug),
    onSuccess: async () => {
      await refresh()
      onDeleted()
    },
  })
  return (
    <DialogForm title={t('cartoDomainDeleteTitle', { label: domain.label })} onClose={onClose} onSubmit={() => remove.mutate()}>
      <p>{t('cartoDomainDeleteConfirm', { count: members })}</p>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <DialogFoot busy={remove.isPending} busyText={t('cartoDomainDeleting')} submitText={t('cartoDomainDeleteYes')} danger onClose={onClose} />
    </DialogForm>
  )
}
