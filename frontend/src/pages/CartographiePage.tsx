import { useMemo, useState, useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router-dom'
import { api } from '../apiClient'
import type { ArchimateTypeInfo, CartoCatalog, CartoDecisionSummary, CartoProcessSummary, CartoSequenceSummary, CartoTypeSummary, CartoTypeOverview } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useWorkspace } from '../workspace'
import { asciiLower } from '../slug'
import { AddTypeDialog } from '../cartographie/AddTypeDialog'
import { ArchimateIcon } from '../cartographie/ArchimateIcon'
import { ObjectsTab, RELATIONS_FILTER, newObjectPath } from '../cartographie/ObjectsTab'
import { ModelsTab, MODELS_TAB_PATH } from '../cartographie/ModelsTab'
import { NewModelDialog } from '../cartographie/NewModelDialog'
import { ProcessesTab, PROCESSES_TAB_PATH } from '../cartographie/ProcessesTab'
import { AttachProcessDialog, ImportProcessDialog, NewProcessDialog } from '../cartographie/ProcessDialogs'
import { DecisionsTab, DECISIONS_TAB_PATH } from '../cartographie/DecisionsTab'
import { AttachDecisionDialog, ImportDecisionDialog, NewDecisionDialog } from '../cartographie/DecisionDialogs'
import { SequencesTab, SEQUENCES_TAB_PATH } from '../cartographie/SequencesTab'
import { AttachSequenceDialog, ImportSequenceDialog, NewSequenceDialog } from '../cartographie/SequenceDialogs'
import { detailChoices } from '../cartographie/detailStandards'
import { useAddToThemes } from '../themes/AddToThemesDialog'
import { NO_DOMAIN, useCartoDomains, useOpenDomain } from '../cartographie/CartoDomains'
import type { DomainTarget } from '../cartographie/CartoDomains'
import { usePlaceInDomain } from '../cartographie/PlaceInDomain'
import { WikiHelp } from '../components/WikiHelp'
import { DMN_SETTINGS_PATH } from '../cartographie/DmnSettingsPage'
import { SEQUENCE_ICONS_PATH } from '../cartographie/sequenceIcons'
import type { WikiTopic } from '../components/WikiHelp'
import {
  CREATE,
  DELETE,
  DIAGRAM_ARCHIMATE,
  DIAGRAM_BPMN,
  DIAGRAM_DMN,
  DIAGRAM_SEQUENCE,
  UPDATE,
  cartoKind,
  diagramKind,
  useKindRights,
} from '../kindRights'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Écrans de la cartographie (epic « Cartographie — types et objets ») : Types
// (ticket e7521e80, /cartographie/types), Objets (ticket 6f71bcba,
// /cartographie/objets), Modèles (ticket 5a05c7bb, /cartographie/modeles), Séquences
// (epic « Cartographie — diagrammes de séquence », /cartographie/sequences), Processus
// (epic « Cartographie — processus BPMN », ticket 7e061c3e, /cartographie/processus) et
// Décisions (epic « Cartographie — décisions DMN », /cartographie/decisions).
// D'abord des onglets d'un même écran, ce sont des écrans indépendants ouverts depuis
// le menu « Cartographie ▾ » du haut (ticket 1bea81d8, Gael). Une seule couleur,
// celle de l'application (Gael : pas de couleurs de couche ArchiMate) ; la couche
// se lit dans le texte. Les écritures vont dans le brouillon de la personne, sur
// toute branche (comme les Référentiels) ; la barre du brouillon est celle du Layout.

/** L'adresse de la fenêtre d'édition d'un type (ticket 5c39d4df). */
export function cartoTypePath(slug: string): string {
  return `/cartographie/types/${encodeURIComponent(slug)}`
}

/** Pseudo-couche des types de relation, pour le filtre. */
export const RELATION_LAYER = 'relation'

export function layerOf(info: ArchimateTypeInfo | undefined): string {
  if (!info) return ''
  return info.kind === 'relation' ? RELATION_LAYER : info.layer
}

export function CartographiePage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
      </main>
    )
  }
  return <CartographieScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

export const OBJECTS_TAB_PATH = '/cartographie/objets'
export const TYPES_PATH = '/cartographie/types'

type Screen = 'types' | 'objects' | 'models' | 'sequences' | 'processes' | 'decisions'

// La page d'aide du wiki de chaque liste (ticket ba275df4).
const LIST_HELP: Record<Screen, WikiTopic> = {
  types: 'cartoTypes',
  objects: 'cartoObjects',
  models: 'cartoModels',
  sequences: 'cartoSequences',
  processes: 'cartoProcesses',
  decisions: 'cartoDecisions',
}


function CartographieScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  // Les capacités de CET espace, pas l'union de tous (ticket 86c29891).
  const space = useSpaceCapabilities(spaceId)
  const canWrite = space.can('cartographie:write')
  // L'import d'une séquence « depuis raw » (ticket 4ddec033) lit raw : `sources:read`.
  const canReadRaw = space.can('sources:read')
  // « Ajouter dans un thème » depuis le menu « … » d'une vignette (ticket c3b4d25d) : sans
  // `themes:write`, `open` est nul et l'entrée n'est pas montrée.
  const themes = useAddToThemes(spaceId, branchId)
  const [adding, setAdding] = useState(false)
  const [newModel, setNewModel] = useState(false)
  const [processDialog, setProcessDialog] = useState<'new' | 'import' | null>(null)
  const [attaching, setAttaching] = useState<CartoProcessSummary | null>(null)
  const [decisionDialog, setDecisionDialog] = useState<'new' | 'import' | null>(null)
  const [attachingDecision, setAttachingDecision] = useState<CartoDecisionSummary | null>(null)
  const [sequenceDialog, setSequenceDialog] = useState<'new' | 'import' | null>(null)
  const [attachingSequence, setAttachingSequence] = useState<CartoSequenceSummary | null>(null)
  const { pathname, search } = useLocation()
  // Liste filtrée sur un type : « Nouvel objet » s'ouvre avec ce type (Gael, 07/12/2026).
  const filteredType = new URLSearchParams(search).get('type') ?? ''
  // /cartographie (ancien écran à onglets) ouvre les Objets.
  const tab: Screen = pathname.startsWith(TYPES_PATH)
    ? 'types'
    : pathname.startsWith(MODELS_TAB_PATH)
      ? 'models'
      : pathname.startsWith(SEQUENCES_TAB_PATH)
        ? 'sequences'
        : pathname.startsWith(PROCESSES_TAB_PATH)
          ? 'processes'
          : pathname.startsWith(DECISIONS_TAB_PATH)
            ? 'decisions'
            : 'objects'
  const objectsTab = tab === 'objects'
  // Chaque écran ne charge que ce qu'il affiche (le catalogue, petit, sert partout).
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const list = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
    enabled: tab === 'types' || objectsTab,
  })
  // L'aperçu au survol des vignettes de types (Gael, 13/12/2026) : chargé avec l'onglet,
  // sous la clé « carto-types » pour être relu quand un type change.
  const typesOverview = useQuery({
    queryKey: ['carto-types', 'survol', spaceId, branchId],
    queryFn: () => api.getCartoTypesOverview(spaceId, branchId),
    enabled: tab === 'types',
  })
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: tab !== 'types',
  })
  const models = useQuery({
    queryKey: ['carto-models', spaceId, branchId],
    queryFn: () => api.listCartoModels(spaceId, branchId),
    enabled: tab === 'models',
  })
  const processes = useQuery({
    queryKey: ['carto-processes', spaceId, branchId],
    queryFn: () => api.listCartoProcesses(spaceId, branchId),
    enabled: tab === 'processes',
  })
  const decisions = useQuery({
    queryKey: ['carto-decisions', spaceId, branchId],
    queryFn: () => api.listCartoDecisions(spaceId, branchId),
    enabled: tab === 'decisions',
  })
  const sequences = useQuery({
    queryKey: ['carto-sequences', spaceId, branchId],
    queryFn: () => api.listCartoSequences(spaceId, branchId),
    enabled: tab === 'sequences',
  })
  const writableBranch = !(
    list.data?.readonly ??
    objects.data?.readonly ??
    models.data?.readonly ??
    processes.data?.readonly ??
    false
  )
  const editable = canWrite && writableBranch
  const types = list.data?.types ?? []
  // « Nouvel objet » (ticket e33f145d) : dès qu'un type d'objet de l'espace peut être créé,
  // même sans `cartographie:write` (réglage par type), et jamais sur la version publiée.
  const can = useKindRights(spaceId)
  // Chaque type de diagramme se règle à part (ticket 6aee9bd6) : créer / importer, modifier
  // (rattacher), supprimer ; sans réglage, `cartographie:write` comme avant. Hors des
  // diagrammes eux-mêmes, un bouton sans droit reste masqué (décision de Gael).
  const diagram = (type: string) => ({
    create: writableBranch && can(diagramKind(type), CREATE),
    update: writableBranch && can(diagramKind(type), UPDATE),
    delete: writableBranch && can(diagramKind(type), DELETE),
  })
  const modelRights = diagram(DIAGRAM_ARCHIMATE)
  const processRights = diagram(DIAGRAM_BPMN)
  const decisionRights = diagram(DIAGRAM_DMN)
  const sequenceRights = diagram(DIAGRAM_SEQUENCE)
  // Domaines (epic f2143af8) : ranger un élément demande, comme au serveur (enabler
  // c3d55735), `cartographie:write` ET le droit de modifier son genre de diagramme ; gérer
  // les domaines, `cartographie:write` sur une branche modifiable. Sans droit, les entrées
  // sont absentes (décision de Gael : un bouton sans droit reste masqué).
  const places = usePlaceInDomain(spaceId, branchId)
  const placer = (rights: { update: boolean }) => (canWrite && rights.update ? places.open : null)
  const diagramTab = tab === 'models' || tab === 'sequences' || tab === 'processes' || tab === 'decisions'
  const domainList = useCartoDomains(spaceId, branchId, diagramTab)
  const openDomain = useOpenDomain()
  // Le domaine ouvert, où « + Nouveau … » crée (ticket c3980ec3) ; null à la racine et dans
  // « Sans domaine ». Un domaine ouvert mais introuvable (supprimé) ne reçoit rien.
  const namedOpen = diagramTab && openDomain !== null && openDomain !== NO_DOMAIN
  const found = namedOpen ? (domainList.data?.domains ?? []).find((d) => d.slug === openDomain) : undefined
  const createIn: DomainTarget | null = found ? { slug: found.slug, label: found.label } : null
  // Dans un domaine, créer range aussi : le bouton du haut suit la vignette « + Nouveau »
  // (créer ET ranger, sinon rien) plutôt que de créer hors du domaine qu'on regarde.
  const createHere = (rights: { create: boolean; update: boolean }) =>
    rights.create && (!namedOpen || (createIn !== null && placer(rights) !== null))
  // Chaque domaine ouvert repart de filtres vides, comme `ContratsPage` (`key={domain}`) : un
  // texte tapé à la racine pour trouver un domaine par son libellé ne filtre pas ensuite ses
  // éléments, qui ne portent pas ce mot.
  const tabKey = openDomain ?? ''
  const relationArchimate = new Set((catalog.data?.types ?? []).filter((ty) => ty.kind === 'relation').map((ty) => ty.name))
  const canCreateObject =
    !(objects.data?.readonly ?? list.data?.readonly ?? false) &&
    types.some((ty) => !relationArchimate.has(ty.archimate) && can(cartoKind(ty.slug, false), CREATE))
  const errors = [catalog.error, list.error, objects.error, models.error, processes.error, decisions.error, sequences.error].flatMap(
    (e) => (e ? errorMessages(t, e) : []),
  )
  const subtitle = {
    types: 'cartoSubtitle',
    objects: 'cartoObjectsSubtitle',
    models: 'cartoModelsSubtitle',
    sequences: 'cartoSequencesSubtitle',
    processes: 'cartoProcessesSubtitle',
    decisions: 'cartoDecisionsSubtitle',
  }[tab]
  const title = {
    types: 'cartoTabTypes',
    objects: 'cartoTabObjects',
    models: 'cartoTabModels',
    sequences: 'cartoTabSequences',
    processes: 'cartoTabProcesses',
    decisions: 'cartoTabDecisions',
  }[tab]
  // Ce qu'un diagramme peut détailler : les objets dont le type accepte son standard
  // (`x-details`, tickets 2b16e67b et 2e089666) — un processus BPMN ne détaille pas une
  // décision, une décision DMN qu'un type `dmn`, une séquence qu'une interaction `sequence`.
  const businessProcesses = detailChoices(objects.data?.objects ?? [], 'bpmn')
  const processKeys = new Set((processes.data?.processes ?? []).map((p) => p.key))
  const detailedByDmn = detailChoices(objects.data?.objects ?? [], 'dmn')
  const decisionKeys = new Set((decisions.data?.decisions ?? []).map((d) => d.key))
  const detailedBySequence = detailChoices(objects.data?.objects ?? [], 'sequence')
  const sequenceKeys = new Set((sequences.data?.sequences ?? []).map((s) => s.key))
  return (
    <main>
      <div className="breadcrumb">{t('cartoTitle')}</div>
      <div className="page-head">
        <div>
          <h1 className="page-title">{t(title)}</h1>
          <p className="page-sub">{t(subtitle)}</p>
        </div>
        {/* L'aide de la liste affichée (ticket ba275df4). */}
        <WikiHelp topic={LIST_HELP[tab]} />
        {/* Personnalisation des diagrammes DMN (ticket 78636c31) : pour qui administre la
            configuration de la cartographie, comme l'écran des types. */}
        {canWrite && tab === 'decisions' ? (
          <Link to={DMN_SETTINGS_PATH} className="btn">
            {t('dmnSettingsLink')}
          </Link>
        ) : null}
        {/* Catalogue d'icônes des séquences (feature 2299a04a) : lisible par tous ceux qui
            voient les séquences ; l'écran masque l'écriture sans « Cartographie : modifier ». */}
        {tab === 'sequences' ? (
          <Link to={SEQUENCE_ICONS_PATH} className="btn">
            {t('sequenceIconsLink')}
          </Link>
        ) : null}
        {canCreateObject && objectsTab ? (
          <Link to={newObjectPath(filteredType !== RELATIONS_FILTER ? filteredType : undefined)} className="btn btn-primary">
            {t('cartoNewObject')}
          </Link>
        ) : null}
        {createHere(processRights) && tab === 'processes' ? (
          <div className="page-actions">
            <button type="button" className="btn" onClick={() => setProcessDialog('import')}>
              {t('cartoImportProcess')}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => setProcessDialog('new')}>
              {t('cartoNewProcess')}
            </button>
          </div>
        ) : null}
        {createHere(decisionRights) && tab === 'decisions' ? (
          <div className="page-actions">
            <button type="button" className="btn" onClick={() => setDecisionDialog('import')}>
              {t('cartoImportDecision')}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => setDecisionDialog('new')}>
              {t('cartoNewDecision')}
            </button>
          </div>
        ) : null}
        {createHere(sequenceRights) && tab === 'sequences' ? (
          <div className="page-actions">
            {/* Import d'un fichier Mermaid ou PlantUML, ou d'un diagramme collecté dans raw. */}
            <button type="button" className="btn" onClick={() => setSequenceDialog('import')}>
              {t('cartoImportSequence')}
            </button>
            <button type="button" className="btn btn-primary" onClick={() => setSequenceDialog('new')}>
              {t('cartoNewSequence')}
            </button>
          </div>
        ) : null}
        {createHere(modelRights) && tab === 'models' ? (
          <button type="button" className="btn btn-primary" onClick={() => setNewModel(true)}>
            {t('cartoNewModel')}
          </button>
        ) : null}
        {tab === 'types' ? (
          <div className="page-actions">
            {/* Comment les types se relient (ticket 12fd37ad) : retiré du menu Cartographie,
                atteint d'ici, à côté de « Ajouter » (Gael, 03/12/2026). Lecture seule : visible
                sans le droit de modifier. */}
            <Link to="/cartographie/liaisons" className="btn">
              {t('cartoTabLiaisons')}
            </Link>
            {editable ? (
              <button type="button" className="btn btn-primary" onClick={() => setAdding(true)}>
                {t('cartoAdd')}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      <ErrorList messages={errors} />
      {list.isLoading ||
      catalog.isLoading ||
      objects.isLoading ||
      models.isLoading ||
      processes.isLoading ||
      decisions.isLoading ||
      sequences.isLoading ? (
        <p className="muted">{t('loading')}</p>
      ) : null}
      {catalog.data && list.data && tab === 'types' ? (
        <TypesTab
          catalog={catalog.data}
          types={types}
          overview={typesOverview.data?.types ?? null}
          editable={editable}
          onAdd={() => setAdding(true)}
        />
      ) : null}
      {catalog.data && list.data && objects.data && objectsTab ? (
        <ObjectsTab
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog.data}
          types={types}
          objects={objects.data.objects}
          editable={editable}
        />
      ) : null}
      {models.data && objects.data && tab === 'models' ? (
        <ModelsTab
          key={tabKey}
          spaceId={spaceId}
          branchId={branchId}
          models={models.data.models}
          objects={objects.data.objects}
          editable={modelRights.create}
          canDelete={modelRights.delete}
          onTheme={themes.open}
          onPlace={placer(modelRights)}
          canManageDomains={editable}
          onNew={() => setNewModel(true)}
        />
      ) : null}
      {processes.data && tab === 'processes' ? (
        <ProcessesTab
          key={tabKey}
          spaceId={spaceId}
          branchId={branchId}
          processes={processes.data.processes}
          editable={processRights.create}
          canUpdate={processRights.update}
          canDelete={processRights.delete}
          onTheme={themes.open}
          onPlace={placer(processRights)}
          canManageDomains={editable}
          onNew={() => setProcessDialog('new')}
          onImport={() => setProcessDialog('import')}
          onAttach={setAttaching}
        />
      ) : null}
      {decisions.data && tab === 'decisions' ? (
        <DecisionsTab
          key={tabKey}
          spaceId={spaceId}
          branchId={branchId}
          decisions={decisions.data.decisions}
          editable={decisionRights.create}
          canUpdate={decisionRights.update}
          canDelete={decisionRights.delete}
          onTheme={themes.open}
          onPlace={placer(decisionRights)}
          canManageDomains={editable}
          onNew={() => setDecisionDialog('new')}
          onImport={() => setDecisionDialog('import')}
          onAttach={setAttachingDecision}
        />
      ) : null}
      {sequences.data && tab === 'sequences' ? (
        <SequencesTab
          key={tabKey}
          spaceId={spaceId}
          branchId={branchId}
          sequences={sequences.data.sequences}
          editable={sequenceRights.create}
          canUpdate={sequenceRights.update}
          canDelete={sequenceRights.delete}
          onTheme={themes.open}
          onPlace={placer(sequenceRights)}
          canManageDomains={editable}
          onNew={() => setSequenceDialog('new')}
          onImport={() => setSequenceDialog('import')}
          onAttach={setAttachingSequence}
        />
      ) : null}
      {themes.dialog}
      {places.dialog}
      {sequenceDialog === 'new' ? (
        <NewSequenceDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={detailedBySequence}
          taken={sequenceKeys}
          domain={createIn}
          onClose={() => setSequenceDialog(null)}
        />
      ) : null}
      {sequenceDialog === 'import' ? (
        <ImportSequenceDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={detailedBySequence}
          taken={sequenceKeys}
          fromRaw={canReadRaw}
          domain={createIn}
          onClose={() => setSequenceDialog(null)}
        />
      ) : null}
      {attachingSequence ? (
        <AttachSequenceDialog
          spaceId={spaceId}
          branchId={branchId}
          sequence={attachingSequence}
          choices={detailedBySequence}
          onClose={() => setAttachingSequence(null)}
        />
      ) : null}
      {decisionDialog === 'new' ? (
        <NewDecisionDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={detailedByDmn}
          taken={decisionKeys}
          domain={createIn}
          onClose={() => setDecisionDialog(null)}
        />
      ) : null}
      {decisionDialog === 'import' ? (
        <ImportDecisionDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={detailedByDmn}
          taken={decisionKeys}
          domain={createIn}
          onClose={() => setDecisionDialog(null)}
        />
      ) : null}
      {attachingDecision ? (
        <AttachDecisionDialog
          spaceId={spaceId}
          branchId={branchId}
          decision={attachingDecision}
          choices={detailedByDmn}
          onClose={() => setAttachingDecision(null)}
        />
      ) : null}
      {processDialog === 'new' ? (
        <NewProcessDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={businessProcesses}
          taken={processKeys}
          domain={createIn}
          onClose={() => setProcessDialog(null)}
        />
      ) : null}
      {processDialog === 'import' ? (
        <ImportProcessDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={businessProcesses}
          taken={processKeys}
          domain={createIn}
          onClose={() => setProcessDialog(null)}
        />
      ) : null}
      {attaching ? (
        <AttachProcessDialog
          spaceId={spaceId}
          branchId={branchId}
          process={attaching}
          choices={businessProcesses}
          onClose={() => setAttaching(null)}
        />
      ) : null}
      {newModel && catalog.data && models.data ? (
        <NewModelDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog.data}
          rules={models.data.rules}
          taken={new Set(models.data.models.map((m) => m.slug))}
          domain={createIn}
          onClose={() => setNewModel(false)}
        />
      ) : null}
      {adding && catalog.data ? (
        <AddTypeDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog.data}
          types={types}
          onClose={() => setAdding(false)}
        />
      ) : null}
    </main>
  )
}

function TypesTab({
  catalog,
  types,
  overview,
  editable,
  onAdd,
}: {
  catalog: CartoCatalog
  types: CartoTypeSummary[]
  /** L'aperçu au survol, par slug ; null tant qu'il n'est pas chargé. */
  overview: Record<string, CartoTypeOverview> | null
  editable: boolean
  onAdd: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState('')
  const [layers, setLayers] = useState<string[]>([])
  const [archimate, setArchimate] = useState('')
  const byName = useMemo(() => new Map(catalog.types.map((ty) => [ty.name, ty])), [catalog])
  const titles = useMemo(() => new Map(types.map((ty) => [ty.slug, ty.title])), [types])
  const layerChoices = [...catalog.layers, { key: RELATION_LAYER, label: t('cartoLayerRelations') }]
  // Le filtre « type ArchiMate » ne propose que les types sur lesquels l'espace repose.
  const used = catalog.types.filter((ty) => types.some((s) => s.archimate === ty.name))
  const needle = asciiLower(name.trim())
  const shown = types.filter((s) => {
    const info = byName.get(s.archimate)
    if (needle && !asciiLower(`${s.title} ${s.slug}`).includes(needle)) return false
    if (layers.length > 0 && !layers.includes(layerOf(info))) return false
    return !archimate || s.archimate === archimate
  })
  const toggle = (key: string) =>
    setLayers((current) => (current.includes(key) ? current.filter((k) => k !== key) : [...current, key]))
  // Vue « en vrac » ou « par type ArchiMate » (ticket eefff429, Gael : « les regrouper
  // par type ou en vrac ») : plusieurs types de l'espace reposent souvent sur le même
  // type ArchiMate. Préférence de la personne, gardée dans son navigateur.
  const [grouping, setGrouping] = useState<TypesGrouping>(readGrouping)
  const chooseGrouping = (next: TypesGrouping) => {
    setGrouping(next)
    try {
      localStorage.setItem(GROUPING_KEY, next)
    } catch {
      // Stockage indisponible (navigation privée) : la vue vaut pour cette visite.
    }
  }
  const groups = grouping === 'archimate' ? groupByArchimate(shown, catalog, byName) : []
  const addCard = editable ? (
    <button type="button" className="carto-card carto-card-add" onClick={onAdd}>
      {t('cartoAdd')}
    </button>
  ) : null
  return (
    <>
      {types.length > 0 ? (
        <div className="panel carto-filters">
          <input
            type="search"
            className="input carto-filter-name"
            aria-label={t('cartoFilterName')}
            placeholder={t('cartoFilterName')}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <div className="carto-filter-group" role="group" aria-label={t('cartoFilterLayer')}>
            <span className="carto-filter-label">{t('cartoFilterLayer')}</span>
            {layerChoices.map((layer) => (
              <button
                key={layer.key}
                type="button"
                className={`curation-chip${layers.includes(layer.key) ? ' active' : ''}`}
                aria-pressed={layers.includes(layer.key)}
                onClick={() => toggle(layer.key)}
              >
                {layer.label}
              </button>
            ))}
          </div>
          <label className="carto-filter-group">
            <span className="carto-filter-label">{t('cartoFilterArchimate')}</span>
            <select className="select" value={archimate} onChange={(e) => setArchimate(e.target.value)}>
              <option value="">{t('cartoFilterAll')}</option>
              {used.map((ty) => (
                <option key={ty.name} value={ty.name}>
                  {ty.label}
                </option>
              ))}
            </select>
          </label>
          <div className="carto-filter-group" role="group" aria-label={t('cartoTypesView')}>
            <span className="carto-filter-label">{t('cartoTypesView')}</span>
            {(['flat', 'archimate'] as TypesGrouping[]).map((key) => (
              <button
                key={key}
                type="button"
                className={`curation-chip${grouping === key ? ' active' : ''}`}
                aria-pressed={grouping === key}
                onClick={() => chooseGrouping(key)}
              >
                {t(`cartoTypesView_${key}`)}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      {types.length === 0 && !editable ? <p className="empty-note">{t('cartoEmpty')}</p> : null}
      {types.length > 0 && shown.length === 0 ? <p className="empty-note">{t('cartoFilterNone')}</p> : null}
      {grouping === 'archimate' ? (
        <>
          {groups.map((group) => (
            <section key={group.name} className="carto-types-section" aria-label={group.label}>
              <h2 className="carto-types-section-title">
                {group.info ? <ArchimateIcon svg={group.info.icon} /> : null}
                <span>{group.label}</span>
                <span className="muted">({group.types.length})</span>
              </h2>
              <div className="carto-grid">
                {group.types.map((s) => (
                  <TypeCard key={s.slug} summary={s} info={group.info} overview={overview?.[s.slug] ?? null} titles={titles} />
                ))}
              </div>
            </section>
          ))}
          {addCard ? <div className="carto-grid">{addCard}</div> : null}
        </>
      ) : (
        <div className="carto-grid">
          {shown.map((s) => (
            <TypeCard key={s.slug} summary={s} info={byName.get(s.archimate)} overview={overview?.[s.slug] ?? null} titles={titles} />
          ))}
          {addCard}
        </div>
      )}
    </>
  )
}

type TypesGrouping = 'flat' | 'archimate'
const GROUPING_KEY = 'ossie-carto-types-grouping'

function readGrouping(): TypesGrouping {
  try {
    return localStorage.getItem(GROUPING_KEY) === 'archimate' ? 'archimate' : 'flat'
  } catch {
    return 'flat'
  }
}

/** Les types affichés, un groupe par type ArchiMate : couches dans l'ordre du
 * catalogue, relations en dernier, puis par libellé ; un groupe vide n'existe pas. */
function groupByArchimate(
  types: CartoTypeSummary[],
  catalog: CartoCatalog,
  byName: Map<string, ArchimateTypeInfo>,
): { name: string; label: string; info: ArchimateTypeInfo | undefined; types: CartoTypeSummary[] }[] {
  const order = [...catalog.layers.map((l) => l.key), RELATION_LAYER]
  const rank = (info: ArchimateTypeInfo | undefined) => {
    const at = order.indexOf(layerOf(info))
    return at < 0 ? order.length : at
  }
  const groups = new Map<string, CartoTypeSummary[]>()
  for (const s of types) groups.set(s.archimate, [...(groups.get(s.archimate) ?? []), s])
  return [...groups.entries()]
    .map(([name, list]) => {
      const info = byName.get(name)
      return { name, label: info?.label ?? name, info, types: list }
    })
    .sort((a, b) => rank(a.info) - rank(b.info) || a.label.localeCompare(b.label, 'fr'))
}

function TypeCard({
  summary,
  info,
  overview = null,
  titles = new Map(),
}: {
  summary: CartoTypeSummary
  info: ArchimateTypeInfo | undefined
  overview?: CartoTypeOverview | null
  titles?: Map<string, string>
}) {
  const { t } = useTranslation()
  const hoverId = useId()
  // Une vignette de la moitié droite de l'écran ouvre sa bulle vers la gauche : calée à
  // gauche, elle dépasserait de l'écran sur la dernière colonne.
  const [flip, setFlip] = useState(false)
  const place = (e: { currentTarget: HTMLElement }) =>
    setFlip(e.currentTarget.getBoundingClientRect().left > window.innerWidth / 2)
  return (
    <Link
      to={cartoTypePath(summary.slug)}
      className={`carto-card carto-card-link${summary.state === 'created' ? ' carto-card-new' : ''}${flip ? ' carto-type-hover-flip' : ''}`}
      aria-label={summary.title}
      aria-describedby={overview ? hoverId : undefined}
      onMouseEnter={place}
      onFocus={place}
    >
      <div className="carto-card-head">
        <h2 className="carto-card-title">{summary.title}</h2>
        {/* Un cadenas quand le type verrouille ses objets importés (Gael, 13/12/2026 : « un
            petit cadenas pour identifier les objets lockés ») ; le survol dit lequel. */}
        {overview?.locks.imported || overview?.locks.creation ? (
          <span
            className="carto-type-lock"
            role="img"
            aria-label={lockText(t, overview.locks)}
            title={lockText(t, overview.locks)}
          >
            🔒
          </span>
        ) : null}
        {summary.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {summary.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
      </div>
      <div className="carto-card-archimate">
        {info ? <ArchimateIcon svg={info.icon} /> : null}
        <span className="mono">{info?.label ?? summary.archimate}</span>
      </div>
      <div className="carto-card-counts">
        <span>{t('cartoPropertiesCount', { count: summary.properties })}</span>
        <span>{t('cartoObjectsCount', { count: summary.objects })}</span>
      </div>
      {overview ? <TypeHover id={hoverId} overview={overview} titles={titles} /> : null}
    </Link>
  )
}

/** Ce que verrouille un type, en une phrase : objets importés, création, ou les deux. */
function lockText(t: (key: string) => string, locks: { imported: boolean; creation: boolean }): string {
  return [locks.imported ? t('cartoTypeLockImported') : null, locks.creation ? t('cartoTypeLockCreation') : null]
    .filter(Boolean)
    .join(' · ')
}

/** Au-delà, la liste se coupe : une vignette se survole, elle ne se lit pas comme une fiche. */
const HOVER_MAX = 8

/**
 * Ce que montre la vignette d'un type au survol ou au focus clavier (Gael, 13/12/2026 :
 * « au survol de la souris, affiche la description, les sources possibles et les
 * destinations possibles ») : la règle effective, celle de « + Relier… ».
 */
function TypeHover({ id, overview, titles }: { id: string; overview: CartoTypeOverview; titles: Map<string, string> }) {
  const { t } = useTranslation()
  const title = (slug: string) => titles.get(slug) ?? slug
  const ends = (list: CartoTypeOverview['sources']): string[] =>
    overview.relation
      ? (list as string[]).map(title)
      : (list as { type: string; relations: string[] }[]).map(
          (end) => `${title(end.type)} (${end.relations.map(title).join(', ')})`,
        )
  const line = (label: string, items: string[]) => (
    <div>
      <dt>{label}</dt>
      <dd>
        {items.length === 0
          ? t('cartoTypeHoverNone')
          : items.length > HOVER_MAX
            ? `${items.slice(0, HOVER_MAX).join(', ')} ${t('cartoTypeHoverMore', { count: items.length - HOVER_MAX })}`
            : items.join(', ')}
      </dd>
    </div>
  )
  return (
    <div id={id} className="carto-type-hover" role="tooltip">
      <p className={overview.description ? 'carto-type-hover-description' : 'muted'}>
        {overview.description || t('cartoTypeDescriptionNone')}
      </p>
      <dl>
        {line(t('cartoTypeHoverSources'), ends(overview.sources))}
        {line(t('cartoTypeHoverDestinations'), ends(overview.destinations))}
      </dl>
    </div>
  )
}
