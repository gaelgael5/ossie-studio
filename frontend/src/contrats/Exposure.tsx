import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { ContratExposure, ContratFormat } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { SLUG_MAX_LENGTH, slugify, slugLetters } from '../slug'
import { suggestedContratKey } from './ContratsPage'
import { contratPath } from './paths'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { OwnerField, ownerLabel, useCartoObjectIndex } from './ContractOwnerSection'
import { matchesBooleanQuery, parseBooleanQuery } from '../search/booleanQuery'

// « Exposer » depuis l'explorateur raw (ticket 072448de). Gael : « Les contrats trouvés
// par la collecte (Git) restent dans raw, où on les voit comme aujourd'hui. Ce qui
// change, c'est qu'on peut les marquer « exposé », et ils apparaissent alors dans
// l'espace Contrats. On peut flaguer de la doc pour être exposé à côté du contrat. »
// Rien n'est copié : l'espace Contrats écrit une version (ou un document) qui pointe
// vers raw. Badges visibles avec « Contrats : lire », actions avec « Contrats : modifier ».

// Le marqueur de version en fin de radical (`-v1.0`, `-v2`, `_v3.1`, `.v1`) : Gael ne veut
// pas de version dans le nom du contrat (15/12/2026, ticket 5ae20732), pour que les versions
// successives d'un même fichier proposent le même nom et se rangent dans le même contrat.
const VERSION_MARK = /[-_.]v\d+(?:[._-]\d+)*$/i
const FILE_EXTENSION = /\.(ya?ml|json)$/i

/** Nom et clé proposés pour un nouveau contrat exposé. Gael, 15/12/2026 (ticket 5ae20732,
 * après essai sur test1) : « le remplissage des champs est inversé. Je ne veux pas de
 * version dans le nom du contrat. Je ne veux pas non plus de .yaml dans la clé. » Nom :
 * `CTR-` et le radical du fichier sans suffixe de collecte ni version ; clé : le nom du
 * fichier sans extension, sans préfixe. Sans radical (copie d'avant nommée du seul suffixe)
 * ou sans fichier : le titre du contrat collecté, la clé suivant le nom (clé vide ici).
 * Gael, 15/12/2026 : « quand tu mappes le Nom, remplace les - par des espaces ». */
export function exposeProposal(
  file: { name: string; key: string } | undefined,
  title: string,
): { name: string; key: string } {
  if (!file?.key) return { name: title.trim(), key: '' }
  const stem = file.key.replace(VERSION_MARK, '') || file.key
  return {
    name: suggestedContratKey(stem).replace(/-/g, ' '),
    key: fileKey(file.name.replace(FILE_EXTENSION, '')),
  }
}

/** La clé tirée d'un nom de fichier. Au-delà de la longueur d'une clé, `slugify` coupe la
 * fin ; or les fichiers reconstruits depuis le code d'une même application partagent un long
 * début et ne diffèrent qu'à la fin : coupés, ils proposaient tous la même clé (Gael,
 * 17/12/2026 : « ça donne des clefs identiques »). Un nom trop long garde son début et finit
 * par une empreinte du nom complet : la clé reste stable pour un même fichier et distincte
 * d'un fichier voisin. Écarté : garder la fin, que les fichiers voisins partagent aussi
 * (suffixe de collecte) ; numéroter selon les clés prises, qui changerait la clé d'un même
 * fichier d'une exposition à l'autre. */
export function fileKey(stem: string): string {
  const letters = slugLetters(stem).replace(/^-+|-+$/g, '')
  if (letters.length <= SLUG_MAX_LENGTH) return letters.toUpperCase()
  const print = fingerprint(letters)
  const head = letters.slice(0, SLUG_MAX_LENGTH - print.length - 1).replace(/-+$/, '')
  return `${head}-${print}`.toUpperCase()
}

/** Empreinte courte et stable d'un texte (FNV-1a sur 32 bits, en base 36). */
function fingerprint(text: string): string {
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash.toString(36)
}

/** Forme de comparaison des noms : casse et tirets ignorés. Un contrat exposé quand le nom
 * proposé gardait ses tirets (`CTR-STOCKS`) reste reconnu sous le nom à espaces. */
function sameName(name: string): string {
  return name.toLocaleLowerCase().replace(/-/g, ' ').trim()
}

/** Valeur de la liste des domaines qui ouvre la saisie d'un nouveau domaine. */
const NEW_DOMAIN = '__new__'

// `raw-contracts-all` : la page « Exploration des contrats » (ticket 5f34499f), dont
// l'appel unique porte aussi les expositions.
// Valeurs du filtre par propriétaire : tous, ou les contrats sans propriétaire (une
// référence d'objet `type/CLÉ` contient toujours une barre, ces valeurs jamais).
const ALL_OWNERS = '*'
const NO_OWNER = '-'

const INVALIDATED = ['contrats', 'contrat', 'contrat-exposures', 'raw-contracts-all', 'draft', 'draftChanges']

/** Ce que l'espace Contrats expose d'une source, par chemin d'origine. `preloaded` : les
 * expositions déjà lues par l'appelant ; aucune requête n'est alors lancée. */
export function useContratExposures(
  spaceId: string,
  branchId: string,
  source: string,
  preloaded?: ContratExposure[],
) {
  const caps = useSpaceCapabilities(spaceId).caps
  const query = useQuery({
    queryKey: ['contrat-exposures', spaceId, branchId, source],
    queryFn: () => api.listContratExposures(spaceId, branchId, source),
    enabled: caps.includes('contrats:read') && !!source && preloaded === undefined,
    retry: false,
  })
  const byPath = new Map<string, ContratExposure[]>()
  for (const e of preloaded ?? query.data?.exposures ?? []) byPath.set(e.path, [...(byPath.get(e.path) ?? []), e])
  return {
    byPath,
    canRead: caps.includes('contrats:read'),
    canWrite: caps.includes('contrats:write'),
  }
}

/** Badges « Exposé · <clé> » d'une vignette (lecture seule). */
export function ExposedBadges({ exposures }: { exposures: ContratExposure[] | undefined }) {
  const { t } = useTranslation()
  if (!exposures?.length) return null
  return (
    <>
      {exposures.map((e) => (
        <span key={`${e.contract_key}-${e.item}`} className="raw-badge raw-badge-exposed">
          {t('exposedBadge', { key: e.contract_key })}
        </span>
      ))}
    </>
  )
}

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => Promise.all(INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
}

/**
 * Le bandeau « Exposé » d'un contrat ou d'un document de raw : un badge par contrat qui
 * l'expose (lien vers le contrat, « Ne plus exposer »), et l'action « Exposer… ».
 */
export function ExposurePanel({
  spaceId,
  branchId,
  source,
  path,
  target,
  exposures,
}: {
  spaceId: string
  branchId: string
  source: string
  /** Chemin d'origine du contrat ou du markdown dans le dépôt. */
  path: string
  /** Les expositions de la source déjà lues par l'appelant (page « Exploration des
   * contrats », ticket 5f34499f : un seul appel pour toute la liste, pas une requête par
   * ligne). Absentes : le panneau les lit lui-même, comme dans l'explorateur raw. */
  exposures?: ContratExposure[]
  /** `title` d'une version : le titre du contrat collecté ; `file` : son fichier collecté
   * et la clé de ce fichier, qui donnent le nom et la clé proposés (ticket d3b5a4d9). */
  target:
    | { kind: 'version'; format: ContratFormat; title?: string; file?: { name: string; key: string } }
    | { kind: 'document'; title: string }
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const { byPath, canRead, canWrite } = useContratExposures(spaceId, branchId, source, exposures)
  const [exposing, setExposing] = useState(false)
  const unexpose = useMutation({
    mutationFn: (e: ContratExposure) =>
      e.kind === 'version'
        ? api.removeContratVersion(spaceId, branchId, e.contract_key, e.item)
        : api.removeContratDocument(spaceId, branchId, e.contract_key, e.item),
    onSuccess: () => invalidate(),
  })
  if (!canRead) return null
  const mine = (byPath.get(path) ?? []).filter((e) => e.kind === target.kind)
  return (
    <div className="row exposure-panel">
      {mine.map((e) => (
        <span key={`${e.contract_key}-${e.item}`} className="row">
          <Link to={contratPath(e.contract_key)} className="raw-badge raw-badge-exposed">
            {t('exposedBadge', { key: e.contract_key })}
          </Link>
          {canWrite ? (
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={unexpose.isPending && unexpose.variables === e}
              busyText={t('contratSaving')}
              onClick={() => unexpose.mutate(e)}
            >
              {t('unexpose')}
            </BusyButton>
          ) : null}
        </span>
      ))}
      {/* Un fichier collecté n'est la version que d'un seul contrat (Gael, 04/12/2026 :
          « après l'ajout du contrat, j'ai encore un bouton Exposer ») : exposé, le bouton
          disparaît ; « Ne plus exposer » le rend. Un markdown peut documenter plusieurs
          contrats : le bouton reste. */}
      {canWrite && !(target.kind === 'version' && mine.length > 0) ? (
        <button type="button" className="btn btn-sm" onClick={() => setExposing(true)}>
          {target.kind === 'version' ? t('exposeContract') : t('exposeDocument')}
        </button>
      ) : null}
      <ErrorList messages={unexpose.error ? errorMessages(t, unexpose.error) : []} />
      {exposing && target.kind === 'version' ? (
        <ExposeContractDialog
          spaceId={spaceId}
          branchId={branchId}
          source={source}
          path={path}
          format={target.format}
          title={target.title ?? ''}
          file={target.file}
          onClose={() => setExposing(false)}
        />
      ) : null}
      {exposing && target.kind === 'document' ? (
        <ExposeDocumentDialog
          spaceId={spaceId}
          branchId={branchId}
          source={source}
          path={path}
          title={target.title}
          onClose={() => setExposing(false)}
        />
      ) : null}
    </div>
  )
}

function ExposeContractDialog({
  spaceId,
  branchId,
  source,
  path,
  format,
  title,
  file,
  onClose,
}: {
  spaceId: string
  branchId: string
  source: string
  path: string
  format: ContratFormat
  title: string
  file?: { name: string; key: string }
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const contracts = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  // Le domaine se choisit d'abord (Gael, 07/12/2026 : « il faut proposer de sélectionner le
  // domaine avant ») : il range un nouveau contrat et restreint les contrats existants
  // proposés à ceux de ce domaine. Un seul domaine connu : il est présélectionné.
  const domains = contracts.data?.domains ?? []
  const [pickedDomain, setPickedDomain] = useState<string | null>(null)
  const domainChoice = pickedDomain ?? (domains.length === 1 ? domains[0].slug : '')
  const creatingDomain = domainChoice === NEW_DOMAIN
  // Nouveau domaine : libellé libre, slugifié par le serveur qui le garde pour un domaine neuf.
  const [newDomain, setNewDomain] = useState('')
  const domainSlug = creatingDomain ? slugify(newDomain) : domainChoice
  // Un contrat d'un autre format n'est pas proposé (critère 3), ni un contrat d'un autre domaine.
  const { index: cartoIndexEarly } = useCartoObjectIndex(spaceId, branchId)
  const sameFormat = (contracts.data?.contracts ?? []).filter(
    (c) => c.format === format && !creatingDomain && c.domain === domainChoice,
  )
  // Par défaut, un nouveau contrat (Gael, 07/12/2026 : « quand on choisit le domaine, après on
  // tombe sur un contrat existant ; il faut par défaut tomber sur un nouveau contrat »).
  const [mode, setMode] = useState<'existing' | 'new'>('new')
  const [chosen, setChosen] = useState('')
  // Nom et clé de la règle de nommage de la source, calculés par le serveur (ticket 1ffc4aab :
  // le calcul de l'aperçu de l'onglet « Nommage des contrats », pas une copie ici). Lus une
  // fois par ouverture ; en échec, la fenêtre garde la proposition d'avant la règle.
  const naming = useQuery({
    queryKey: ['contrat-exposure-naming', spaceId, branchId, source, path],
    queryFn: () => api.proposeExposureNaming(spaceId, branchId, source, path),
    retry: false,
  })
  const byRule = naming.data?.by_rule === true ? naming.data : undefined
  // Sans règle : nom et clé proposés depuis le fichier collecté (`exposeProposal`). Une clé
  // saisie à la main n'est plus recalculée.
  const fallback = exposeProposal(file, title)
  const proposal = byRule ? { name: byRule.name, key: byRule.key } : fallback
  const proposedName = proposal.name
  const [name, setName] = useState(proposedName)
  const [key, setKey] = useState('')
  const [keyTouched, setKeyTouched] = useState(false)
  const [version, setVersion] = useState<string | null>(null)
  // La vue de la version (ticket 9cfc2116) : « Aucune » par défaut.
  const [view, setView] = useState('')
  // Gael (ticket d3b5a4d9) : « dans le cas où le système détecte que le nom du contrat existe
  // déjà, il propose contrat existant et présélectionne le contrat. Il affiche une popup pour
  // informer de ce choix. » Décidé une fois à l'arrivée de la liste : la personne peut
  // ensuite repasser en « Un nouveau contrat ». Avec une règle, la reconnaissance se fait par
  // la clé calculée (`byRule.existing`, ci-dessous) : un nom retouché à la main ne la casse
  // plus (Gael, 17/12/2026). Le nom ne sert qu'aux sources sans règle.
  const wanted = byRule ? '' : sameName(proposedName)
  const namesakes = (contracts.data?.contracts ?? []).filter(
    (c) => c.format === format && wanted !== '' && sameName(c.name) === wanted,
  )
  // Plusieurs contrats de ce nom, dans des domaines différents (Gael, 15/12/2026 :
  // « présélection par domaine ») : celui du domaine choisi dans la fenêtre, à l'ouverture
  // comme à chaque changement de domaine ; aucun dans ce domaine, « Un nouveau contrat ».
  // Un seul contrat de ce nom : présélectionné d'office, son domaine compris.
  const namesakeIn = (domain: string) =>
    namesakes.length > 1 ? namesakes.find((c) => c.domain === domain) : undefined
  const [initialized, setInitialized] = useState(false)
  // Le message ne s'affiche qu'une fois par ouverture de la fenêtre : répété à chaque
  // changement de domaine, il interromprait la personne qui compare les domaines.
  const [noticeSeen, setNoticeSeen] = useState(false)
  const [notice, setNotice] = useState('')
  const preselect = (c: { domain: string; key: string; name: string }) => {
    setPickedDomain(c.domain)
    setMode('existing')
    setChosen(c.key)
    if (!noticeSeen) {
      setNotice(c.name)
      setNoticeSeen(true)
    }
  }
  // Décidé quand la liste des contrats et la proposition de la règle sont là (ou que la
  // proposition a échoué : repli sur celle d'avant la règle).
  if (!initialized && contracts.isSuccess && !naming.isPending) {
    setInitialized(true)
    // Le nom arrivé après l'ouverture remplace le nom de repli, sauf s'il a déjà été retouché.
    if (byRule && name === fallback.name) setName(byRule.name)
    // Le domaine de la source (Gael, 19/12/2026 : « s'il est renseigné dans l'exposition tu
    // le remplis par défaut »), s'il est parmi les domaines connus ; un contrat reconnu garde
    // la main, puisqu'il reste dans son domaine.
    const sourceDomain = naming.data?.source_domain ?? ''
    const startDomain = domains.some((d) => d.slug === sourceDomain) ? sourceDomain : domainChoice
    const found = byRule
      ? (byRule.existing ?? undefined)
      : namesakes.length === 1
        ? namesakes[0]
        : namesakeIn(startDomain)
    if (found) preselect(found)
    else if (startDomain !== domainChoice) setPickedDomain(startDomain)
  }
  const effectiveMode = sameFormat.length === 0 ? 'new' : mode
  // Filtre de la liste des contrats existants (Gael, 17/12/2026 : « un filtre avec mot clef
  // recherché et owner ») : mots avec opérateurs et / ou / non (ticket 8e48b01c) sur le nom,
  // la clé et le propriétaire ; propriétaire choisi parmi ceux des contrats proposés.
  const [contractSearch, setContractSearch] = useState('')
  const [ownerFilter, setOwnerFilter] = useState(ALL_OWNERS)
  const expression = parseBooleanQuery(contractSearch)
  const ownerName = (ref: string) => ownerLabel(ref, cartoIndexEarly.get(ref))
  const ownerOptions = [...new Set(sameFormat.map((c) => c.owner).filter((o): o is string => !!o))]
    .map((ref) => ({ ref, label: ownerName(ref) }))
    .sort((a, b) => a.label.localeCompare(b.label))
  const shown = sameFormat.filter(
    (c) =>
      (ownerFilter === ALL_OWNERS || (ownerFilter === NO_OWNER ? !c.owner : c.owner === ownerFilter)) &&
      (!expression || matchesBooleanQuery(expression, [c.name, c.key, c.owner ? `${c.owner} ${ownerName(c.owner)}` : ''])),
  )
  const chosenInDomain = shown.some((c) => c.key === chosen) ? chosen : ''
  // La clé suit le fichier, plus le nom (ticket 5ae20732) : un nom retouché ne la change pas.
  // Sans fichier connu, elle suit encore le nom, comme avant.
  const target =
    effectiveMode === 'existing'
      ? chosenInDomain || shown[0]?.key || ''
      : keyTouched
        ? key
        : proposal.key || suggestedContratKey(name)
  // Le nom proposé tient compte de la vue (ticket 9cfc2116) : « 1.0 » déjà pris sans vue
  // reste proposé avec une vue. La réponse précédente reste affichée pendant la relecture.
  const proposed = useQuery({
    queryKey: ['contrat-exposed-name', spaceId, branchId, effectiveMode === 'existing' ? target : '', source, path, view],
    queryFn: () =>
      api.suggestExposedVersionName(spaceId, branchId, effectiveMode === 'existing' ? target : '', source, path, view),
    placeholderData: (previous) => previous,
  })
  const views = proposed.data?.views ?? []
  const shownVersion = version ?? proposed.data?.name ?? ''
  // Propriétaire (ticket 83d5fc46). Gael, 17/12/2026 : « a l'exposition je serais capable de
  // remplir le owner automatiquement ». Celui de la source, s'il désigne encore un objet
  // associable (le serveur l'a vérifié), préremplit un nouveau contrat ; la personne peut le
  // changer ou le vider. `null` : pas retouché, il suit la proposition arrivée après l'ouverture.
  const sourceOwner = naming.data?.source_owner ?? ''
  const [ownerChoice, setOwnerChoice] = useState<string | null>(null)
  const owner = ownerChoice ?? sourceOwner
  const cartoIndex = cartoIndexEarly
  // Vers un contrat existant, le serveur pose celui de la source seulement si le contrat n'en a
  // pas, jamais à la place d'un autre : la fenêtre l'annonce avant « Exposer ».
  const targetContract = effectiveMode === 'existing' ? sameFormat.find((c) => c.key === target) : undefined
  const ownerSet = targetContract && !targetContract.owner && sourceOwner ? sourceOwner : ''
  const expose = useMutation({
    mutationFn: () =>
      api.exposeContratVersion(spaceId, branchId, {
        key: target.trim(),
        // Le nom ne sert qu'à créer un contrat : vers un contrat existant, rien.
        name: effectiveMode === 'new' ? name.trim() : '',
        create: effectiveMode === 'new',
        version: shownVersion.trim(),
        source,
        path,
        // Sans vue, le corps reste celui d'avant les vues.
        ...(view ? { view } : {}),
        // Le libellé tel que saisi : le serveur le slugifie et le garde pour un domaine neuf.
        ...(effectiveMode === 'new' ? { domain: creatingDomain ? newDomain.trim() : domainChoice } : {}),
        // Proposition illisible et champ pas retouché : rien d'envoyé, le serveur prend alors
        // lui-même celui de la source plutôt qu'un « aucun » que la personne n'a pas choisi.
        ...(effectiveMode === 'new' && (naming.isSuccess || ownerChoice !== null) ? { owner } : {}),
      }),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('exposeContractTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          expose.mutate()
        }}
      >
        <h2>{t('exposeContractTitle')}</h2>
        <p className="muted small">{t('exposeContractIntro', { path, format: t(`contratFormatLabel.${format}`) })}</p>
        <label className="field">
          <span>{t('contratDomain')}</span>
          <select
            className="input"
            aria-label={t('contratDomain')}
            value={domainChoice}
            onChange={(e) => {
              setPickedDomain(e.target.value)
              setVersion(null)
              // Chaque domaine repart sur « Un nouveau contrat » (Gael, 07/12/2026 ; ticket
              // c43ce3e4) : gardé, le mode « existant » visait d'office le premier contrat du
              // nouveau domaine, que la personne n'a pas choisi. Nom et clé saisis restent.
              // Sauf un homonyme dans ce domaine (présélection par domaine, ci-dessus).
              setMode('new')
              setChosen('')
              const found = namesakeIn(e.target.value)
              if (found) preselect(found)
            }}
            autoFocus
          >
            <option value="" disabled>
              {t('contratDomainChoose')}
            </option>
            {domains.map((d) => (
              <option key={d.slug} value={d.slug}>
                {d.label}
              </option>
            ))}
            <option value={NEW_DOMAIN}>{t('contratDomainNewOption')}</option>
          </select>
        </label>
        {creatingDomain ? (
          <label className="field">
            <span>{t('contratsDomainLabel')}</span>
            <input
              className="input"
              aria-label={t('contratsDomainLabel')}
              value={newDomain}
              onChange={(e) => setNewDomain(e.target.value)}
              autoFocus
            />
            <span className="muted small">
              {domainSlug ? t('contratDomainHelp', { domain: domainSlug }) : t('contratDomainRequired')}
            </span>
          </label>
        ) : null}
        {domainChoice ? (
          <>
            {sameFormat.length > 0 ? (
              <div className="carto-filter-group" role="group" aria-label={t('exposeTarget')}>
                {(['existing', 'new'] as const).map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={`curation-chip${effectiveMode === value ? ' active' : ''}`}
                    aria-pressed={effectiveMode === value}
                    onClick={() => {
                      setMode(value)
                      setVersion(null)
                    }}
                  >
                    {t(`exposeTarget_${value}`)}
                  </button>
                ))}
              </div>
            ) : (
              <p className="muted small">{t('exposeNoContractInDomain')}</p>
            )}
            {effectiveMode === 'existing' ? (
              <>
                <div className="form-grid">
                  <label className="field">
                    <span>{t('exposeContractSearch')}</span>
                    <input
                      type="search"
                      className="input"
                      value={contractSearch}
                      title={t('searchSyntaxHint')}
                      onChange={(e) => {
                        setContractSearch(e.target.value)
                        setVersion(null)
                      }}
                    />
                  </label>
                  <label className="field">
                    <span>{t('exposeContractOwnerFilter')}</span>
                    <select
                      className="input"
                      value={ownerFilter}
                      onChange={(e) => {
                        setOwnerFilter(e.target.value)
                        setVersion(null)
                      }}
                    >
                      <option value={ALL_OWNERS}>{t('exposeOwnerFilterAll')}</option>
                      <option value={NO_OWNER}>{t('exposeOwnerFilterNone')}</option>
                      {ownerOptions.map((o) => (
                        <option key={o.ref} value={o.ref}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                {shown.length === 0 ? (
                  <p className="muted small">{t('exposeContractFilterEmpty')}</p>
                ) : (
                  <label className="field">
                    <span>{t('exposeContractChoice')}</span>
                    <select
                      className="input"
                      value={target}
                      onChange={(e) => {
                        setChosen(e.target.value)
                        setVersion(null)
                      }}
                    >
                      {shown.map((c) => (
                        <option key={c.key} value={c.key}>
                          {c.name} ({c.key})
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </>
            ) : (
              <>
                <label className="field">
                  <span>{t('contratName')}</span>
                  <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
                </label>
                <label className="field">
                  <span>{t('contratKey')}</span>
                  <input
                    className="input mono"
                    aria-label={t('contratKey')}
                    value={target}
                    onChange={(e) => {
                      setKeyTouched(true)
                      setKey(e.target.value.toUpperCase())
                    }}
                  />
                </label>
                <OwnerField
                  spaceId={spaceId}
                  branchId={branchId}
                  value={owner}
                  onChange={setOwnerChoice}
                  label={t('contratOwner')}
                  hint={sourceOwner ? t('exposeOwnerHint') : undefined}
                />
              </>
            )}
            {ownerSet ? (
              <p className="muted small" role="status">
                {t('exposeOwnerSet', { owner: ownerLabel(ownerSet, cartoIndex.get(ownerSet)) })}
              </p>
            ) : null}
            <label className="field">
              <span>{t('contratVersionName')}</span>
              <input
                className="input mono"
                aria-label={t('contratVersionName')}
                value={shownVersion}
                onChange={(e) => setVersion(e.target.value.toLowerCase())}
              />
            </label>
            {/* Seulement quand le format a des vues déclarées dans les Réglages : sans elles,
                il n'y aurait que « Aucune » à choisir. */}
            {views.length > 0 ? (
              <label className="field">
                <span>{t('contratView')}</span>
                <select
                  className="input"
                  aria-label={t('contratView')}
                  value={view}
                  onChange={(e) => {
                    setView(e.target.value)
                    setVersion(null)
                  }}
                >
                  <option value="">{t('contratViewNone')}</option>
                  {views.map((v) => (
                    <option key={v.key} value={v.key}>
                      {v.label}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </>
        ) : null}
        <ErrorList messages={expose.error ? errorMessages(t, expose.error) : []} />
        {notice ? (
          <div className="modal-backdrop">
            <div role="alertdialog" aria-modal="true" aria-label={t('exposeExistingTitle')} className="panel modal-panel stack">
              <p>{t('exposeExistingNotice', { name: notice })}</p>
              <div className="row modal-foot">
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => setNotice('')}
                  autoFocus
                >
                  {t('exposeExistingOk')}
                </button>
              </div>
            </div>
          </div>
        ) : null}
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={expose.isPending}
            busyText={t('contratSaving')}
            disabled={
              !domainSlug || !target.trim() || !shownVersion.trim() || (effectiveMode === 'new' && !name.trim())
            }
          >
            {t('exposeConfirm')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

function ExposeDocumentDialog({
  spaceId,
  branchId,
  source,
  path,
  title,
  onClose,
}: {
  spaceId: string
  branchId: string
  source: string
  path: string
  title: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const invalidate = useInvalidate()
  const contracts = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  const all = contracts.data?.contracts ?? []
  const [chosen, setChosen] = useState('')
  const target = chosen || all[0]?.key || ''
  const detail = useQuery({
    queryKey: ['contrat', spaceId, branchId, target],
    queryFn: () => api.getContrat(spaceId, branchId, target),
    enabled: !!target,
  })
  const stem = (path.split('/').pop() ?? path).replace(/\.(md|markdown)$/i, '')
  const [docKey, setDocKey] = useState(
    stem
      .normalize('NFD')
      .replace(/[̀-ͯ]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, ''),
  )
  const [subject, setSubject] = useState(title)
  const [version, setVersion] = useState('')
  const expose = useMutation({
    mutationFn: () =>
      api.addContratDocument(spaceId, branchId, target, {
        key: docKey.trim(),
        subject: subject.trim(),
        version,
        source,
        path,
      }),
    onSuccess: async () => {
      await invalidate()
      onClose()
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('exposeDocumentTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          expose.mutate()
        }}
      >
        <h2>{t('exposeDocumentTitle')}</h2>
        <p className="muted small">{t('exposeDocumentIntro', { path })}</p>
        {contracts.isSuccess && all.length === 0 ? <p className="muted">{t('exposeNoContract')}</p> : null}
        <label className="field">
          <span>{t('exposeContractChoice')}</span>
          <select
            className="input"
            value={target}
            onChange={(e) => {
              setChosen(e.target.value)
              setVersion('')
            }}
          >
            {all.map((c) => (
              <option key={c.key} value={c.key}>
                {c.name} ({c.key})
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>{t('contratDocumentKey')}</span>
          <input
            className="input mono"
            aria-label={t('contratDocumentKey')}
            value={docKey}
            onChange={(e) => setDocKey(e.target.value.toLowerCase())}
          />
        </label>
        <label className="field">
          <span>{t('contratDocumentSubject')}</span>
          <input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} />
        </label>
        <label className="field">
          <span>{t('contratDocumentVersion')}</span>
          <select className="input" value={version} onChange={(e) => setVersion(e.target.value)}>
            <option value="">{t('contratDocumentNoVersion')}</option>
            {(detail.data?.versions ?? []).map((v) => (
              <option key={v.name} value={v.name}>
                {v.name}
              </option>
            ))}
          </select>
        </label>
        <ErrorList messages={expose.error ? errorMessages(t, expose.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={expose.isPending}
            busyText={t('contratSaving')}
            disabled={!target || !docKey.trim() || !subject.trim()}
          >
            {t('exposeConfirm')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}
