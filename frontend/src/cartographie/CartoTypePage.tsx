import { useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { fileProblemLine } from './problemLine'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { api, cartoImports } from '../apiClient'
import type { ArchimateTypeInfo, CartoCatalog, CartoCategories, CartoComputed, CartoConstraint, CartoDetailDocument, CartoRelationComputed, CartoTypeDetail } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import SchemaEditor from '../referentiels/SchemaEditor'
import { technicalNames } from './propertySettings'
import { renamedEntry } from '../propertyGrid/PropertyInspector'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { fromVisual, modelText, parseModel } from '../referentiels/modelRules'
import type { RefModel } from '../referentiels/modelRules'
import { UnsavedProvider, useSaveDirty, useSaveShortcut, useSwitchGuard, useUnsaved } from '../referentiels/unsaved'
import { ImportsTab } from '../imports/ImportsTab'
import { RelationLabels } from './RelationLabels'
import { TYPE_SECTION_PREFIX, TypeDefinition } from './TypeDefinition'
import { NO_ALLOWED_LINKS, TypeAllowedLinks } from './TypeAllowedLinks'
import { TypeLocks } from './TypeLocks'
import { NO_KEY_RULE, TypeKeyRule, sameKeyRule } from './TypeKeyRule'
import { TypePresentations } from './TypePresentations'
import { GABARITS_EDITOR_ID, TypeProducers } from './TypeProducers'
import { TypeViews } from './TypeViews'
import { ArchimateIcon } from './ArchimateIcon'
import { TypeObjects } from './TypeObjects'
import { followConstraints, sameConstraints } from './ConstraintField'
import { BASE_FIELDS, followComputed, sameComputed, sameRelationComputed } from './ComputedField'
import { followProperties, PropertyCategories, sameCategories } from './PropertyCategories'
import { RELATIONS, TypeRelations, readDeviations, writeDeviations } from './TypeRelations'
import type { Deviations } from './TypeRelations'
import { IconButton } from '../components/IconButton'
import { TypeInspector } from './TypeInspector'
import type { SaveProblem } from './TypeInspector'
import { TYPE_TRIGRAM_FIELD as TYPE_TRIGRAM_KEY, TypeTrigramField, typeTrigramBlocks } from './TypeTrigramField'
import { RelationStyleField, STYLE_KEY, validStyle } from './RelationStyleField'
import { RelationAsObjectField, AS_OBJECT_KEY } from './RelationAsObjectField'
import { SourceOwnerField, SOURCE_OWNER_KEY } from './SourceOwnerField'
import { SequenceIconField } from './SequenceIconField'
import { SEQUENCE_ICON_KEY, useSequenceIcons } from './sequenceIcons'
import type { CartoRelationStyle } from '../apiClient'
import { ObjectOriginBack } from './ObjectOriginBack'
import { ProblemSummary } from './ProblemSummary'
import { RelationRepair, isRepairable, withoutRepaired } from './RelationRepair'
import { DetailDocumentLinks, TypeDetailStandards, declaredDetails, detailsValue, orderedDetails } from './TypeDetailStandards'
import { WikiHelp } from '../components/WikiHelp'
import type { WikiTopic } from '../components/WikiHelp'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Fenêtre d'édition d'un type de cartographie (ticket 5c39d4df), sur le modèle de
// l'onglet Modèle des Référentiels : propriétés de base ArchiMate en lecture
// seule, propriétés ajoutées dans l'éditeur visuel (jsonjoy-builder) et le YAML
// (Monaco), sur le même document en mémoire. Le slug et le type ArchiMate sont
// figés ; renommer change le libellé (`title`). Retirer une propriété utilisée par
// des objets est refusé, ici avant l'envoi et par le serveur.

const EDITOR_ID = 'carto-type'
const ARCHIMATE = 'x-archimate'
// Ce que le fichier d'un type garde (format f8167ae1) : le reste serait perdu,
// le serveur le refuse ; on le dit avant l'envoi.
// `x-details` : le document de détail d'un processus ou d'une décision (ticket 2b16e67b),
// contrôlé par le serveur. Absent d'ici, il rendait tout type BPMN/DMN impossible à
// enregistrer depuis son écran (bug 62320c92). Il s'édite dans le bloc « Diagrammes
// associables » du Résumé (ticket 2e089666).
// `x-trigram` : le trigramme du type (ticket 68e9dbd1), saisi dans le Résumé.
// `x-as-object` : « vu comme un objet » d'un type de relation (ticket 09a64d56), coché dans le Résumé.
// `x-source-owner` : « associable aux sources » d'un composant ou service applicatif (ticket de0043eb).
// `x-style` : le style du trait d'un type de relation (ticket 19e6b7fe), réglé dans le Résumé.
const TYPE_KEYS = new Set(['$schema', 'title', 'description', ARCHIMATE, 'type', 'properties', 'required', RELATIONS, 'x-details', TYPE_TRIGRAM_KEY, STYLE_KEY, AS_OBJECT_KEY, SOURCE_OWNER_KEY, SEQUENCE_ICON_KEY])
type Tab = 'summary' | 'properties' | 'relations' | 'imports' | 'producers'

// La page d'aide du wiki de chaque onglet (ticket ba275df4).
const TAB_HELP: Record<Tab, WikiTopic> = {
  summary: 'cartoTypeSummary',
  properties: 'cartoTypeProperties',
  relations: 'cartoTypeRelations',
  imports: 'cartoTypeImports',
  producers: 'cartoTypeProducers',
}


export function CartoTypePage() {
  const ws = useWorkspace()
  const { slug = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return (
    <UnsavedProvider>
      <CartoTypeScreen key={slug} spaceId={ws.spaceId} branchId={ws.branchId} slug={slug} />
    </UnsavedProvider>
  )
}

function CartoTypeScreen({ spaceId, branchId, slug }: { spaceId: string; branchId: string; slug: string }) {
  const { t } = useTranslation()
  // Les capacités de CET espace (ticket 86c29891).
  const space = useSpaceCapabilities(spaceId)
  const canWrite = space.can('cartographie:write')
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const detail = useQuery({
    queryKey: ['carto-type', spaceId, branchId, slug],
    queryFn: () => api.getCartoType(spaceId, branchId, slug),
  })
  useOpenedDocument(
    spaceId,
    detail.data
      ? { documentType: 'carto_type', name: detail.data.title || slug, url: `/cartographie/types/${encodeURIComponent(slug)}` }
      : null,
  )
  const errors = [
    ...(catalog.error ? errorMessages(t, catalog.error) : []),
    ...(detail.error ? errorMessages(t, detail.error) : []),
  ]
  return (
    <main className="stack">
      <ErrorList messages={errors} />
      {detail.isLoading || catalog.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {detail.error ? (
        <ObjectOriginBack spaceId={spaceId} branchId={branchId} to="/cartographie/types">
          {t('cartoBackToTypes')}
        </ObjectOriginBack>
      ) : null}
      {/* Monté une fois les droits de l'espace lus (ticket 86c29891) : un éditeur de texte
          ouvert en écriture puis repassé en lecture seule perdrait la saisie en cours. */}
      {detail.data && catalog.data && !space.pending ? (
        <TypeEditor
          key={detail.data.slug}
          spaceId={spaceId}
          branchId={branchId}
          detail={detail.data}
          catalog={catalog.data}
          readOnly={!canWrite}
        />
      ) : null}
    </main>
  )
}

/**
 * La fenêtre « Modifier le type » de la fiche d'un objet (ticket dc564209, Gael :
 * « ça fait l'édition directement dans la fenêtre sans rebondir dans la gestion des
 * types ») : l'onglet Propriétés du type, tel quel, par-dessus la fiche. Elle
 * s'inscrit au registre des modifications de la fiche (pas de second fournisseur :
 * la garde de navigation n'en supporte qu'un).
 */
export function TypeEditDialog({
  spaceId,
  branchId,
  slug,
  onClose,
}: {
  spaceId: string
  branchId: string
  slug: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const detail = useQuery({
    queryKey: ['carto-type', spaceId, branchId, slug],
    queryFn: () => api.getCartoType(spaceId, branchId, slug),
  })
  const errors = [
    ...(catalog.error ? errorMessages(t, catalog.error) : []),
    ...(detail.error ? errorMessages(t, detail.error) : []),
  ]
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={t('cartoEditTypeTitle', { type: detail.data?.title ?? slug })} className="panel modal-panel carto-type-dialog stack">
        <ErrorList messages={errors} />
        {detail.isLoading || catalog.isLoading ? <p className="muted">{t('loading')}</p> : null}
        {errors.length > 0 ? (
          <button type="button" className="btn btn-sm" onClick={onClose}>
            {t('close')}
          </button>
        ) : null}
        {detail.data && catalog.data ? (
          <TypeEditor
            key={detail.data.slug}
            spaceId={spaceId}
            branchId={branchId}
            detail={detail.data}
            catalog={catalog.data}
            readOnly={false}
            embedded={{ onClose }}
          />
        ) : null}
      </div>
    </div>
  )
}

/** Ce qui empêche d'enregistrer le document tel qu'il est, avant l'envoi. */
type Guard =
  | { kind: 'keys'; keys: string }
  | { kind: 'archimate' }
  | { kind: 'title' }

function guardOf(model: RefModel, detail: CartoTypeDetail): Guard | null {
  const unsupported = Object.keys(model).filter((k) => !TYPE_KEYS.has(k))
  if (unsupported.length > 0) return { kind: 'keys', keys: unsupported.join(', ') }
  if (model[ARCHIMATE] !== detail.archimate) return { kind: 'archimate' }
  if (typeof model.title !== 'string' || !model.title.trim()) return { kind: 'title' }
  return null
}

/** Les propriétés retirées que des objets renseignent (bug dbbb3d31) : elles ne
 *  bloquent plus l'enregistrement, une confirmation dit combien de valeurs partent. */
function removedInUse(model: RefModel, detail: CartoTypeDetail): { property: string; count: number }[] {
  const kept = model.properties ?? {}
  return Object.entries(detail.usage)
    .filter(([property, count]) => count > 0 && !(property in kept))
    .map(([property, count]) => ({ property, count }))
}

function TypeEditor({
  spaceId,
  branchId,
  detail,
  catalog,
  readOnly,
  embedded,
}: {
  spaceId: string
  branchId: string
  detail: CartoTypeDetail
  catalog: CartoCatalog
  readOnly: boolean
  /** Dans la fenêtre « Modifier le type » de la fiche d'un objet (ticket dc564209) :
   * l'onglet Propriétés seul, ses propres Annuler / Enregistrer / Fermer. */
  embedded?: { onClose: () => void }
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  // Créer un référentiel depuis l'exhaustivité d'une propriété (ticket f16cdab5).
  const canWriteReferentiels = useSpaceCapabilities(spaceId).can('referentiels:write')
  const info = catalog.types.find((ty) => ty.name === detail.archimate)
  const layer = catalog.layers.find((l) => l.key === info?.layer)?.label ?? (info?.kind === 'relation' ? t('cartoLayerRelations') : '')
  const [text, setText] = useState(detail.yaml)
  // Le document relu (enregistré, propriété ajoutée par un import…) remplace le texte
  // de l'éditeur sans remonter l'écran : l'onglet ouvert et l'import en cours restent
  // affichés (Gael : « il faut rester sur l'écran »). Avant, une clé sur le YAML
  // remontait tout et ramenait à l'onglet « Propriétés ».
  const [shown, setShown] = useState(detail.yaml)
  // Les catégories (ticket fc3d76ee) suivent la même règle que le texte : relues,
  // elles remplacent celles en mémoire.
  const [cats, setCats] = useState<CartoCategories>(detail.categories)
  const [shownCats, setShownCats] = useState(detail.categories)
  // Contraintes des propriétés (ticket 1a0b1abb) : même règle, enregistrées avec le type.
  const savedConstraints = useMemo(() => detail.constraints ?? [], [detail.constraints])
  const [constraints, setConstraints] = useState<CartoConstraint[]>(savedConstraints)
  const [shownConstraints, setShownConstraints] = useState(savedConstraints)
  // Champs calculés (ticket 3846b80d) : même règle, enregistrés avec le type.
  const savedComputed = useMemo(() => detail.computed ?? [], [detail.computed])
  const [computed, setComputed] = useState<CartoComputed[]>(savedComputed)
  const [shownComputed, setShownComputed] = useState(savedComputed)
  // Propriétés masquées dans les grilles (ticket cfb749d4) : même règle, enregistrées avec le type.
  const savedHidden = useMemo(() => detail.hidden ?? [], [detail.hidden])
  const [hidden, setHidden] = useState<string[]>(savedHidden)
  const [shownHidden, setShownHidden] = useState(savedHidden)
  // Réglages par propriété du fichier d'extension (contrôle, ticket 2cdb871a) : même
  // règle, enregistrés avec le type. La catégorie y figure aussi mais se règle par `cats`.
  const savedSettings = useMemo(() => detail.proprietes ?? {}, [detail.proprietes])
  const [settings, setSettings] = useState<Record<string, PropertySettings>>(savedSettings)
  const [shownSettings, setShownSettings] = useState(savedSettings)
  // Identifiant généré (ticket 7734ac1c) : même règle, enregistré avec le type.
  const savedKeyRule = useMemo(() => detail.identifiant ?? NO_KEY_RULE, [detail.identifiant])
  const [keyRule, setKeyRule] = useState(savedKeyRule)
  const [shownKeyRule, setShownKeyRule] = useState(savedKeyRule)
  // Règles par couple de la page Relations (ticket 692dcd89) : même règle.
  const savedRelationComputed = useMemo(() => detail.relation_computed ?? [], [detail.relation_computed])
  const [relationComputed, setRelationComputed] = useState<CartoRelationComputed[]>(savedRelationComputed)
  const [shownRelationComputed, setShownRelationComputed] = useState(savedRelationComputed)
  // Ticket c945c778 : le document en cours, moins les écarts que « Corriger » vient de
  // retirer du fichier, et le YAML que la correction a rendu. Relu, ce YAML ne remplace
  // pas le texte : les modifications non enregistrées sont gardées.
  const [rebased, setRebased] = useState<{ yaml: string; text: string } | null>(null)
  // Ticket 042e28a1 : un type relu après une écriture faite ailleurs (compagnon, autre
  // onglet) ne remplace plus en silence les modifications en cours ; un message le dit
  // et propose de recharger. Après un enregistrement de l'écran (`ownSave`), la relecture
  // remplace le texte comme avant ; un import ne se lance qu'avec un type enregistré.
  const [ownSave, setOwnSave] = useState(false)
  const [changedElsewhere, setChangedElsewhere] = useState(false)
  // Bug C10 : ce que le dernier enregistrement de l'écran a envoyé. Les champs restent
  // modifiables pendant l'envoi ; une frappe faite entre « Enregistrer » et la relecture qui
  // suit n'est pas dans la version relue, et ne doit pas être remplacée par elle.
  const sent = useRef<string | null>(null)
  const pendingEdits = JSON.stringify([text, cats, constraints, computed, hidden, settings, keyRule, relationComputed])
  const loaded = JSON.stringify([detail.yaml, detail.categories, savedConstraints, savedComputed, savedHidden, savedSettings, savedRelationComputed, savedKeyRule])
  const [seenLoaded, setSeenLoaded] = useState(loaded)
  if (loaded !== seenLoaded) {
    // La relecture qui suit un enregistrement est passée : la suivante vient d'ailleurs.
    setSeenLoaded(loaded)
    if (ownSave) setOwnSave(false)
  }
  let keptEdits = false
  if (rebased && shown !== detail.yaml) {
    setRebased(null)
    if (
      rebased.yaml === detail.yaml &&
      sameCategories(shownCats, detail.categories) &&
      sameConstraints(shownConstraints, savedConstraints) &&
      sameComputed(shownComputed, savedComputed)
    ) {
      setShown(detail.yaml)
      setText(rebased.text)
      keptEdits = true
    }
  }
  // Les propriétés masquées, les réglages par propriété, l'identifiant généré et les
  // règles par couple suivent la même règle que le texte : une modification en cours de
  // l'un d'eux est gardée quand le type est relu après une écriture faite ailleurs.
  const sidesEdited =
    JSON.stringify(hidden) !== JSON.stringify(shownHidden) ||
    JSON.stringify(settings) !== JSON.stringify(shownSettings) ||
    !sameKeyRule(keyRule, shownKeyRule) ||
    JSON.stringify(relationComputed) !== JSON.stringify(shownRelationComputed)
  const sidesReloaded =
    JSON.stringify(shownHidden) !== JSON.stringify(savedHidden) ||
    JSON.stringify(shownSettings) !== JSON.stringify(savedSettings) ||
    !sameKeyRule(shownKeyRule, savedKeyRule) ||
    JSON.stringify(shownRelationComputed) !== JSON.stringify(savedRelationComputed)
  const coreReloaded =
    !keptEdits &&
    (shown !== detail.yaml ||
      !sameCategories(shownCats, detail.categories) ||
      !sameConstraints(shownConstraints, savedConstraints) ||
      !sameComputed(shownComputed, savedComputed))
  if (coreReloaded || sidesReloaded) {
    // Après « Corriger » (`keptEdits`), le texte, les catégories, les contraintes et les
    // champs calculés ont déjà suivi leur propre chemin : seuls les autres réglages restent.
    const editing =
      sidesEdited ||
      (!keptEdits &&
        (text !== shown ||
          !sameCategories(cats, shownCats) ||
          !sameConstraints(constraints, shownConstraints) ||
          !sameComputed(computed, shownComputed)))
    // Après notre enregistrement, la relecture remplace ce qui a été envoyé, sauf si la
    // personne a modifié quelque chose depuis : tout est alors gardé (ce qui n'a pas bougé
    // vaut déjà la version enregistrée), sans message — rien n'est venu d'ailleurs.
    const typedSinceSave = ownSave && sent.current !== null && sent.current !== pendingEdits
    const keep = editing && (!ownSave || typedSinceSave)
    // La version relue devient la référence, pour que la relecture suivante ne se
    // compare pas à l'ancienne.
    setShownHidden(savedHidden)
    setShownSettings(savedSettings)
    setShownKeyRule(savedKeyRule)
    setShownRelationComputed(savedRelationComputed)
    if (!keep) {
      setHidden(savedHidden)
      setSettings(savedSettings)
      setKeyRule(savedKeyRule)
      setRelationComputed(savedRelationComputed)
    }
    if (!keptEdits) {
      setShownComputed(savedComputed)
      setShown(detail.yaml)
      setShownCats(detail.categories)
      setShownConstraints(savedConstraints)
      if (!keep) {
        setComputed(savedComputed)
        setText(detail.yaml)
        setCats(detail.categories)
        setConstraints(savedConstraints)
      }
    }
    // Un « Corriger » ou notre propre enregistrement viennent de l'écran : pas de message.
    if (!keptEdits) setChangedElsewhere(keep && !ownSave)
  }
  // `?onglet=imports` ouvre l'onglet Imports (lien « Importé par » d'une fiche, ticket 3a6ab906).
  const [params] = useSearchParams()
  const [tab, setTab] = useState<Tab>(embedded ? 'properties' : params.get('onglet') === 'imports' ? 'imports' : 'summary')
  // La propriété choisie dans la liste de gauche, que l'Inspecteur montre (ticket
  // 053d7451). `resetId` remonte l'Inspecteur après « Annuler ».
  const [picked, setPicked] = useState<string | null>(null)
  const [resetId, setResetId] = useState(0)
  const pick = setPicked
  // Un réglage refusé reste dans l'Inspecteur : l'enregistrement attend sa correction.
  const [inspectorInvalid, setInspectorInvalid] = useState(false)
  const parsed = useMemo(() => parseModel(text), [text])
  const saved = detail.document as RefModel
  const catsDirty = !sameCategories(cats, detail.categories)
  const constraintsDirty = !sameConstraints(constraints, savedConstraints)
  const computedDirty = !sameComputed(computed, savedComputed)
  const relationComputedDirty = !sameRelationComputed(relationComputed, savedRelationComputed)
  const hiddenDirty = JSON.stringify([...hidden].sort()) !== JSON.stringify([...savedHidden].sort())
  const settingsDirty = JSON.stringify(settings) !== JSON.stringify(savedSettings)
  const keyRuleDirty = !sameKeyRule(keyRule, savedKeyRule)
  const dirty =
    (parsed.ok ? JSON.stringify(parsed.model) !== JSON.stringify(saved) : text !== detail.yaml) || catsDirty || constraintsDirty || computedDirty || relationComputedDirty || hiddenDirty || settingsDirty || keyRuleDirty
  const added = parsed.ok && parsed.model.properties ? Object.keys(parsed.model.properties) : []
  const guard = parsed.ok ? guardOf(parsed.model, detail) : null
  const title = parsed.ok && typeof parsed.model.title === 'string' ? parsed.model.title : detail.title
  const invalidate = () =>
    Promise.all(
      // Les imports aussi : une propriété renommée l'est dans leurs correspondances
      // et leur template (ticket 859579bb).
      // La fiche d'un objet aussi : elle lit le schéma de son type (ticket dc564209).
      // Les valeurs proposées sur la fiche d'un objet suivent les contraintes (ticket 1a0b1abb).
      // La liste des objets aussi : les diagrammes associables de chacun (ticket 2e089666).
      ['carto-types', 'carto-type', 'carto-object', 'carto-objects', 'carto-link-choices', 'draft', 'draftChanges', 'referentielImport', 'referentielImportPreview'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ),
    )
  // Bug dbbb3d31 (Gael : « Retirer aussi les valeurs ») : une propriété retirée encore
  // renseignée demande une confirmation sur place ; confirmée, ses valeurs partent des
  // objets dans le même enregistrement. Une ref, lue au moment de l'envoi.
  const dropping = parsed.ok ? removedInUse(parsed.model, detail) : []
  const [confirmDrop, setConfirmDrop] = useState(false)
  const dropConfirmed = useRef(false)
  const save = useMutation({
    // Les catégories partent avec le type : un seul « Enregistrer », un seul commit.
    // Les contraintes ne partent que modifiées : un agent qui n'en envoie pas garde celles du fichier.
    mutationFn: (model: RefModel) => {
      sent.current = pendingEdits
      return api.saveCartoType(
        spaceId,
        branchId,
        detail.slug,
        model,
        cats,
        constraintsDirty ? constraints : undefined,
        computedDirty ? computed : undefined,
        relationComputedDirty ? relationComputed : undefined,
        dropConfirmed.current,
        hiddenDirty ? hidden : undefined,
        settingsDirty ? settings : undefined,
        keyRuleDirty ? keyRule : undefined,
      )
    },
    onSuccess: () => {
      dropConfirmed.current = false
      setConfirmDrop(false)
      setOwnSave(true)
      return invalidate()
    },
  })
  /** « Enregistrer » : d'abord la confirmation si des valeurs vont partir. */
  const requestSave = (run: () => void) => {
    if (dropping.length > 0 && !dropConfirmed.current) setConfirmDrop(true)
    else run()
  }
  const dropConfirmation =
    confirmDrop && dropping.length > 0 ? (
      <div className="carto-drop-confirm" role="group" aria-label={t('cartoDropTitle')}>
        <ul className="stack">
          {dropping.map((d) => (
            <li key={d.property}>{t('cartoDropLine', { property: d.property, count: d.count })}</li>
          ))}
        </ul>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => setConfirmDrop(false)}>
            {t('refCancel')}
          </button>
          <button
            type="button"
            className="btn btn-sm btn-danger"
            onClick={() => {
              dropConfirmed.current = true
              setConfirmDrop(false)
              if (embedded) {
                if (parsed.ok) save.mutate(parsed.model, { onSuccess: () => embedded.onClose() })
              } else void all.save()
            }}
          >
            {t('cartoDropConfirm')}
          </button>
        </div>
      </div>
    ) : null
  // Écarts `x-relations` caducs retirés du fichier (ticket 18f04aa8).
  const repair = useMutation({
    mutationFn: () => api.repairCartoTypeRelations(spaceId, branchId, detail.slug),
    onSuccess: (answer) => {
      // Ticket c945c778 : type modifié, la correction s'applique aussi au document en
      // cours (l'écriture immédiate du fichier reste) ; sans quoi la relecture remplaçait
      // les modifications, et les garder sans retirer l'écart faisait refuser l'enregistrement.
      if (dirty && parsed.ok) {
        const fields = answer.fixed.map((p) => p.field)
        setRebased({ yaml: answer.yaml, text: modelText(withoutRepaired(parsed.model, fields)) })
      }
      return invalidate()
    },
  })
  const remove = useMutation({
    mutationFn: () => api.deleteCartoType(spaceId, branchId, detail.slug),
    onSuccess: async () => {
      await invalidate()
      navigate('/cartographie/types')
    },
  })
  // Ce que propose le champ « Contrainte » de l'Inspecteur, lu à l'ouverture de l'onglet.
  const targets = useQuery({
    queryKey: ['carto-constraint-targets', spaceId, branchId, detail.slug],
    queryFn: () => api.getCartoConstraintTargets(spaceId, branchId, detail.slug),
    enabled: tab === 'properties' && !readOnly,
  })
  // Trigramme du type (`x-trigram`, ticket 68e9dbd1) : modifiable dans le Résumé, il
  // s'enregistre avec le reste. Une saisie que l'écran sait refusée (mal formée, prise par un
  // autre type, ou vidée alors que le type en avait un) grise l'enregistrement ; un type
  // d'avant le ticket, sans trigramme, s'enregistre encore (Gael le saisit à la main).
  const savedTrigram = detail.trigram ?? ''
  const trigramValue =
    parsed.ok && typeof parsed.model[TYPE_TRIGRAM_KEY] === 'string' ? (parsed.model[TYPE_TRIGRAM_KEY] as string) : parsed.ok ? '' : savedTrigram
  const trigramTypes = detail.space_types ?? []
  const trigramRefused = typeTrigramBlocks(trigramValue, trigramTypes, detail.slug, savedTrigram)
  const setTrigram = (value: string) => {
    if (!parsed.ok) return
    const next: RefModel = { ...parsed.model, [TYPE_TRIGRAM_KEY]: value }
    // Vide pour un type qui n'en avait pas : la clé reste absente (rien à enregistrer).
    if (value === '' && savedTrigram === '') delete next[TYPE_TRIGRAM_KEY]
    setText(modelText(next))
  }
  const saveable = parsed.ok && guard === null && !inspectorInvalid && !trigramRefused
  // Style du trait d'un type de relation (`x-style`, ticket 19e6b7fe) : lu dans le document en
  // mémoire, comme le trigramme, et enregistré avec le reste du type. Seuls ses champs valides
  // sont montrés (une valeur écrite à la main qui ne va pas est signalée par le serveur) ;
  // revenir à la notation retire la clé, pour que le fichier retrouve ses octets.
  const relationStyle: CartoRelationStyle = parsed.ok ? validStyle(parsed.model[STYLE_KEY]) : (detail.style ?? {})
  const setRelationStyle = (style: CartoRelationStyle) => {
    if (!parsed.ok) return
    const next: RefModel = { ...parsed.model }
    if (Object.keys(style).length === 0) delete next[STYLE_KEY]
    else next[STYLE_KEY] = style
    setText(modelText(next))
  }
  // « Vu comme un objet » (`x-as-object`, ticket 09a64d56) : lu dans le document en mémoire et
  // enregistré avec le type ; décoché, la clé est retirée pour que le fichier garde ses octets.
  const asObject = parsed.ok ? parsed.model[AS_OBJECT_KEY] === true : (detail.as_object ?? false)
  const setAsObject = (checked: boolean) => {
    if (!parsed.ok) return
    const next: RefModel = { ...parsed.model }
    if (checked) next[AS_OBJECT_KEY] = true
    else delete next[AS_OBJECT_KEY]
    setText(modelText(next))
  }
  // « Associable aux sources » (`x-source-owner`, ticket de0043eb) : même mécanique que « vu
  // comme un objet » ; décoché, la clé est retirée (jamais `false`).
  const sourceOwner = parsed.ok ? parsed.model[SOURCE_OWNER_KEY] === true : (detail.source_owner ?? false)
  const setSourceOwner = (checked: boolean) => {
    if (!parsed.ok) return
    const next: RefModel = { ...parsed.model }
    if (checked) next[SOURCE_OWNER_KEY] = true
    else delete next[SOURCE_OWNER_KEY]
    setText(modelText(next))
  }
  // « Icône dans les séquences » (`x-sequence-icon`, feature 2299a04a) : même mécanique ;
  // « Aucune » retire la clé. Le catalogue se lit avec « Cartographie : lire », comme la fiche.
  const sequenceIcons = useSequenceIcons(spaceId, branchId, info?.kind !== 'relation')
  const savedIcon = parsed.ok ? parsed.model[SEQUENCE_ICON_KEY] : detail.sequence_icon
  const sequenceIcon = typeof savedIcon === 'string' ? savedIcon : ''
  const setSequenceIcon = (name: string) => {
    if (!parsed.ok) return
    const next: RefModel = { ...parsed.model }
    if (name) next[SEQUENCE_ICON_KEY] = name
    else delete next[SEQUENCE_ICON_KEY]
    setText(modelText(next))
  }
  /** « Annuler », ou « Recharger » après une écriture faite ailleurs : la version enregistrée. */
  const discard = () => {
    setText(detail.yaml)
    setCats(detail.categories)
    setConstraints(savedConstraints)
    setComputed(savedComputed)
    setRelationComputed(savedRelationComputed)
    setHidden(savedHidden)
    setSettings(savedSettings)
    setKeyRule(savedKeyRule)
    setChangedElsewhere(false)
    // Un réglage refusé en attente dans l'Inspecteur est abandonné aussi.
    setResetId((n) => n + 1)
  }
  useUnsaved(
    EDITOR_ID,
    { label: detail.title, dirty: !readOnly && dirty, saveable },
    () => (parsed.ok ? save.mutateAsync(parsed.model) : Promise.reject(new Error('unreadable'))),
    discard,
  )
  // Le bouton « Enregistrer » du haut enregistre aussi le template et les réglages
  // de l'import ouvert (ticket 91ce0a65 : plus de bouton « Enregistrer le template »).
  const all = useSaveDirty(embedded ? [EDITOR_ID] : [EDITOR_ID, 'import', GABARITS_EDITOR_ID])
  const tabRef = useRef<Tab>('summary')
  tabRef.current = tab
  // Dans la fenêtre, Ctrl+S reste celui de la fiche de l'objet : le préfixe ne
  // désigne rien ici, le type s'enregistre par le bouton de la fenêtre.
  useSaveShortcut(() =>
    embedded ? '\u0000' : tabRef.current === 'imports' ? 'import' : tabRef.current === 'producers' ? GABARITS_EDITOR_ID : EDITOR_ID,
  )
  // Changer d'onglet (bug 9cf80cdb) : Résumé, Propriétés et Relations partagent le
  // texte en mémoire, rien à demander entre eux. Imports lit le type enregistré :
  // y aller avec un type modifié le demande. En sortir démonte l'import ouvert :
  // un template, des réglages ou des correspondances en attente le demandent aussi.
  const { guard: guardSwitch, dialog: switchDialog } = useSwitchGuard()
  // « Producteurs de contenu » (epic bc81f597) garde ses gabarits en mémoire : en sortir
  // avec des gabarits modifiés le demande.
  const openTab = (key: Tab) => {
    if (key === tab) return
    // « Relations » montre des sections enregistrées par leur propre bouton (vues,
    // présentations, définition, étiquettes) : en sortir les démonte.
    const leaving = tab === 'producers' ? [GABARITS_EDITOR_ID] : tab === 'relations' ? [TYPE_SECTION_PREFIX] : []
    if (key === 'imports') guardSwitch([EDITOR_ID, 'object:', ...leaving], () => setTab(key))
    else if (tab === 'imports') guardSwitch(['import:', 'import-mapping:'], () => setTab(key))
    // La fiche d'un objet modifiée dans le Résumé (epic « Property grid ») se démonte.
    else if (tab === 'summary') guardSwitch(['object:'], () => setTab(key))
    else if (leaving.length > 0) guardSwitch(leaving, () => setTab(key))
    else setTab(key)
  }
  const onVisual = (schema: Record<string, unknown>) => {
    if (!parsed.ok) return
    // L'éditeur visuel ne connaît que les propriétés : le libellé et le type
    // ArchiMate du document courant sont gardés.
    // Un nom saisi hors règle (« Process ») prend sa forme technique, le nom saisi
    // devient le libellé (bug 95ff4e41).
    const next = technicalNames(fromVisual(parsed.model, schema))
    next[ARCHIMATE] = parsed.model[ARCHIMATE]
    // Une propriété renommée garde sa catégorie, une propriété retirée la perd.
    const after = Object.keys(next.properties ?? {})
    setCats(followProperties(cats, added, after))
    setConstraints(followConstraints(constraints, added, after))
    setComputed(followComputed(computed, added, after))
    // … et ses réglages d'affichage (contrôle, ticket 2cdb871a).
    const followed = followProperties(
      { categories: [], properties: Object.fromEntries(Object.keys(settings).map((k) => [k, k])) },
      added,
      after,
    ).properties
    setSettings(Object.fromEntries(Object.entries(followed).map(([name, old]) => [name, settings[old]])))
    // Même règle pour la propriété montrée dans l'Inspecteur.
    if (picked !== null && !after.includes(picked)) {
      const moved = Object.keys(followProperties({ categories: [], properties: { [picked]: '_' } }, added, after).properties)
      pick(moved[0] ?? null)
    }
    // Les écarts de relations (onglet « Relations ») ne passent pas par l'éditeur
    // visuel : on les garde tels quels.
    if (parsed.model[RELATIONS] !== undefined) next[RELATIONS] = parsed.model[RELATIONS]
    setText(modelText(next))
  }
  const onRelations = (dev: Deviations) => {
    if (!parsed.ok) return
    const next: RefModel = { ...parsed.model }
    const value = writeDeviations(dev)
    if (value === undefined) delete next[RELATIONS]
    else next[RELATIONS] = value
    setText(modelText(next))
  }
  // Le libellé s'enregistre avec le reste (ticket 96f508e9) ; le slug et le type
  // ArchiMate restent figés. Il s'édite derrière un crayon à droite du titre : le
  // champ n'apparaît que le temps de la saisie (ticket 1ad51345).
  const setLabel = (value: string) => {
    if (parsed.ok) setText(modelText({ ...parsed.model, title: value }))
  }
  // La description du type (Gael, 13/12/2026 : « j'ai besoin d'un champ description sur les
  // types ») : mot-clé `description` du schéma, enregistrée avec le reste ; vide, la clé est
  // retirée (le serveur ne l'écrit pas, et un type sans description garde ses octets).
  // Le schéma en cours fait foi : sans la clé, pas de description (reprendre celle du serveur
  // ferait revenir le texte qu'on vient d'effacer).
  const description = parsed.ok
    ? typeof parsed.model.description === 'string'
      ? parsed.model.description
      : ''
    : (detail.description ?? '')
  const setDescription = (value: string) => {
    if (!parsed.ok) return
    const { description: _previous, ...rest } = parsed.model
    void _previous
    setText(modelText(value ? { ...rest, description: value } : rest))
  }
  const [labelDraft, setLabelDraft] = useState<string | null>(null)
  // Échap referme le champ : le blur que le navigateur peut émettre au retrait du
  // champ ne doit pas valider la saisie abandonnée.
  const labelCancelled = useRef(false)
  const commitLabel = () => {
    if (labelDraft !== null && !labelCancelled.current && labelDraft !== title) setLabel(labelDraft)
    labelCancelled.current = false
    setLabelDraft(null)
  }
  // Diagrammes associables (ticket 2e089666) : les standards de `x-details` du modèle en
  // mémoire ; sans la clé, ceux que le serveur lit pour le fichier enregistré (un ancien
  // processus métier sans `x-details` se détaille en BPMN), sauf si elle vient d'être
  // retirée du YAML.
  const savedDeclared = declaredDetails((detail.document as RefModel)['x-details'])
  const modelDeclared = parsed.ok ? declaredDetails(parsed.model['x-details']) : undefined
  const acceptedDetails = orderedDetails(
    modelDeclared ?? (parsed.ok && savedDeclared !== undefined ? [] : (detail.details ?? [])),
  )
  const setDetails = (next: string[]) => {
    if (parsed.ok) setText(modelText({ ...parsed.model, 'x-details': detailsValue(next) }))
  }
  const detailsRefused =
    save.error instanceof ApiRequestError && Array.isArray(save.error.body.error_args?.documents)
      ? (save.error.body.error_args.documents as CartoDetailDocument[])
      : []
  const saveProblems =
    save.error instanceof ApiRequestError && Array.isArray(save.error.body.error_args?.problems)
      ? (save.error.body.error_args.problems as SaveProblem[])
      : []
  return (
    <>
      {embedded ? (
        <div className="row modal-head carto-type-dialog-head">
          <h2>{t('cartoEditTypeTitle', { type: title || detail.slug })}</h2>
          <div className="page-actions">
            <button
              type="button"
              className="btn"
              disabled={!all.dirty}
              onClick={() => {
                all.discard()
                save.reset()
              }}
            >
              {t('refCancel')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={save.isPending || all.busy}
              busyText={t('refSaveBusy')}
              disabled={!all.dirty || !all.saveable}
              onClick={() =>
                requestSave(() => {
                  // Enregistré sans refus : la fenêtre se ferme sur la fiche relue.
                  if (parsed.ok) save.mutate(parsed.model, { onSuccess: () => embedded.onClose() })
                })
              }
            >
              {t('refSave')}
            </BusyButton>
            <button type="button" className="btn" onClick={() => guardSwitch([EDITOR_ID], embedded.onClose)}>
              {t('close')}
            </button>
          </div>
        </div>
      ) : (
      <div>
        <div className="breadcrumb">
          {t('cartoTitle')} › <Link to="/cartographie/types">{t('cartoTabTypes')}</Link> › {detail.slug}
        </div>
        <div className="page-head">
          <div className="carto-type-head">
            {labelDraft !== null ? (
              <input
                className="input page-title carto-type-label-input"
                aria-label={t('cartoTypeLabel')}
                autoFocus
                value={labelDraft}
                onChange={(e) => setLabelDraft(e.target.value)}
                onBlur={commitLabel}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') commitLabel()
                  if (e.key === 'Escape') {
                    labelCancelled.current = true
                    setLabelDraft(null)
                  }
                }}
              />
            ) : (
              <>
                <h1 className="page-title">{title || detail.slug}</h1>
                {!readOnly && parsed.ok ? (
                  <IconButton
                    icon="edit"
                    label={t('cartoTypeLabelEdit')}
                    plain
                    onClick={() => {
                      labelCancelled.current = false
                      setLabelDraft(title)
                    }}
                  />
                ) : null}
              </>
            )}
            {layer ? <span className="carto-layer-chip">{layer}</span> : null}
            {/* L'aide suit l'onglet ouvert (ticket ba275df4). */}
            <WikiHelp topic={TAB_HELP[tab]} className="btn btn-sm" />
          </div>
          {!readOnly ? (
            <div className="page-actions">
              <button
                type="button"
                className="btn"
                disabled={!all.dirty}
                onClick={() => {
                  all.discard()
                  save.reset()
                }}
              >
                {t('refCancel')}
              </button>
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={save.isPending || all.busy}
                busyText={t('refSaveBusy')}
                disabled={!all.dirty || !all.saveable}
                onClick={() => requestSave(() => void all.save())}
              >
                {t('refSave')}
              </BusyButton>
              {/* À droite d'« Enregistrer » (ticket e2b9d7de) : la suppression
                  garde sa confirmation et son motif de refus. */}
              <DeleteType objects={detail.objects} busy={remove.isPending} onDelete={() => remove.mutate()} />
            </div>
          ) : null}
        </div>
        <p className="muted mono small">
          {t('cartoTypeBasedOn', { type: info?.label ?? detail.archimate })} · {detail.path} ·{' '}
          {t('cartoObjectsCount', { count: detail.objects })}
          {detail.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
          {detail.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        </p>
        <ObjectOriginBack spaceId={spaceId} branchId={branchId} to="/cartographie/types">
          {t('cartoBackToTypes')}
        </ObjectOriginBack>
      </div>
      )}
      {changedElsewhere && !readOnly ? (
        <div className="notice row" role="status">
          <span>{t('cartoTypeChangedElsewhere')}</span>
          <button type="button" className="btn btn-sm" onClick={discard}>
            {t('cartoTypeReload')}
          </button>
        </div>
      ) : null}
      <ErrorList
        messages={detail.problems.filter((p) => !isRepairable(p)).map((p) => fileProblemLine(t, p))}
      />
      <RelationRepair
        problems={detail.problems.filter(isRepairable)}
        readOnly={readOnly}
        busy={repair.isPending}
        error={repair.error}
        // Texte illisible et modifié : la correction ne peut pas s'y appliquer, la question
        // habituelle est posée avant que la relecture ne le remplace (ticket c945c778).
        onRepair={() => (dirty && !parsed.ok ? guardSwitch([EDITOR_ID], () => repair.mutate()) : repair.mutate())}
      />
      {/* Sous l'en-tête et non sous les éditeurs : un enregistrement refusé (nom de
          propriété invalide…) passait inaperçu en bas de page (ticket 859579bb). */}
      {dropConfirmation}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {save.error instanceof ApiRequestError && Array.isArray(save.error.body.error_args?.relations) ? (
        <ul className="carto-problems">
          {(save.error.body.error_args.relations as { key: string; source: string; target: string }[]).map((r) => (
            <li key={r.key} className="mono small">
              {r.key} : {r.source} → {r.target}
            </li>
          ))}
        </ul>
      ) : null}
      {detailsRefused.length > 0 ? <DetailDocumentLinks documents={detailsRefused} /> : null}
      {/* Regroupés par propriété et par cause (bug af5b30cf) : une ligne par objet
          rendait la page illisible sur un type de quelques dizaines d'objets. */}
      {saveProblems.length > 0 ? <ProblemSummary problems={saveProblems} typePath={detail.path} /> : null}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      {embedded ? null : (
      <div className="tabs" role="tablist">
        {(['summary', 'properties', 'relations', 'imports', 'producers'] as Tab[]).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`tab${tab === key ? ' active' : ''}`}
            onClick={() => openTab(key)}
          >
            {t(`cartoTypeTab_${key}`)}
          </button>
        ))}
      </div>
      )}
      {switchDialog}
      {/* Le bandeau ArchiMate vit dans l'onglet « Résumé », ouvert en premier
          (ticket e2b9d7de). */}
      {tab === 'summary' ? (
        <>
          <ArchimateBand info={info} archimate={detail.archimate} title={title} />
          <section className="panel stack carto-type-description" aria-label={t('cartoTypeDescription')}>
            <label className="field-label" htmlFor="carto-type-description">
              {t('cartoTypeDescription')}
            </label>
            {readOnly || !parsed.ok ? (
              description.trim() ? (
                <p className="carto-type-description-text">{description}</p>
              ) : (
                <p className="muted small">{t('cartoTypeDescriptionNone')}</p>
              )
            ) : (
              <textarea
                id="carto-type-description"
                className="input"
                rows={3}
                value={description}
                placeholder={t('cartoTypeDescriptionPlaceholder')}
                onChange={(e) => setDescription(e.target.value)}
              />
            )}
          </section>
          <section className="panel carto-type-trigram" aria-label={t('cartoTrigram')}>
            <TypeTrigramField
              id="carto-type-trigram"
              value={trigramValue}
              onChange={setTrigram}
              readOnly={readOnly || !parsed.ok}
              types={trigramTypes}
              ownSlug={detail.slug}
              saved={savedTrigram}
              problems={saveProblems}
            />
          </section>
          {/* Identifiant généré (ticket 7734ac1c), près du trigramme qu'emploie la règle par défaut. */}
          <TypeKeyRule
            spaceId={spaceId}
            branchId={branchId}
            slug={detail.slug}
            trigram={trigramValue}
            value={keyRule}
            onChange={parsed.ok ? setKeyRule : null}
            readOnly={readOnly}
            problems={
              saveProblems.some((p) => p.code.startsWith('key_rule_'))
                ? saveProblems.filter((p) => p.code.startsWith('key_rule_')).map((p) => ({ code: p.code, detail: p.detail ?? '' }))
                : keyRuleDirty
                  ? []
                  : (detail.identifiant_problems ?? [])
            }
          />
          {info?.kind === 'relation' ? (
            // Sur la fiche d'un type de relation seulement (critère 3) ; sans le droit
            // d'écrire les types, la zone se consulte (critère 6).
            <RelationStyleField
              id="carto-type-style"
              value={relationStyle}
              onChange={setRelationStyle}
              readOnly={readOnly || !parsed.ok}
            />
          ) : null}
          {info?.kind === 'relation' ? (
            <RelationAsObjectField
              id="carto-type-as-object"
              checked={asObject}
              onChange={setAsObject}
              readOnly={readOnly || !parsed.ok}
            />
          ) : null}
          {detail.source_owner_allowed ? (
            // Composant ou service applicatif seulement (Gael, 17/12/2026) ; ailleurs, une clé
            // posée à la main est signalée par le serveur parmi les problèmes du type.
            <SourceOwnerField
              id="carto-type-source-owner"
              checked={sourceOwner}
              onChange={setSourceOwner}
              readOnly={readOnly || !parsed.ok}
            />
          ) : null}
          {info?.kind !== 'relation' && sequenceIcons.data?.icons ? (
            // Les objets d'un type sont les participants d'une séquence ; pas un type de relation.
            <SequenceIconField
              value={sequenceIcon}
              icons={sequenceIcons.data.icons}
              onChange={setSequenceIcon}
              readOnly={readOnly || !parsed.ok}
            />
          ) : null}
          {info?.kind !== 'relation' ? (
            <TypeDetailStandards
              allowed={info?.details ?? []}
              accepted={acceptedDetails}
              documents={detail.detail_documents ?? []}
              readOnly={readOnly}
              onChange={parsed.ok ? setDetails : null}
            />
          ) : null}
          <TypeObjects spaceId={spaceId} branchId={branchId} slug={detail.slug} readOnly={readOnly} categories={cats} />
          <TypeLocks
            spaceId={spaceId}
            branchId={branchId}
            slug={detail.slug}
            saved={detail.verrous ?? { objets_importes: false, creation_bloquee: false }}
            readOnly={readOnly}
          />
        </>
      ) : null}
      {tab === 'relations' && info?.kind !== 'relation' ? (
        <>
          <TypePresentations
            spaceId={spaceId}
            branchId={branchId}
            slug={detail.slug}
            saved={detail.presentations ?? []}
            relationTypes={detail.space_types
              .filter((st) => catalog.types.find((ty) => ty.name === st.archimate)?.kind === 'relation')
              .map((st) => ({ slug: st.slug, title: st.title }))}
            objectTypes={detail.space_types
              .filter((st) => catalog.types.find((ty) => ty.name === st.archimate)?.kind !== 'relation')
              .map((st) => ({ slug: st.slug, title: st.title }))}
            readOnly={readOnly}
          />
          <TypeViews
            spaceId={spaceId}
            branchId={branchId}
            slug={detail.slug}
            saved={detail.vues ?? []}
            relationTypes={detail.space_types
              .filter((st) => catalog.types.find((ty) => ty.name === st.archimate)?.kind === 'relation')
              .map((st) => ({ slug: st.slug, title: st.title }))}
            objectTypes={detail.space_types
              .filter((st) => catalog.types.find((ty) => ty.name === st.archimate)?.kind !== 'relation')
              .map((st) => ({ slug: st.slug, title: st.title }))}
            readOnly={readOnly}
          />
        </>
      ) : null}
      {tab === 'relations' && info?.kind === 'relation' ? (
        <TypeDefinition
          spaceId={spaceId}
          branchId={branchId}
          slug={detail.slug}
          saved={detail.definition ?? ''}
          archimateDefinition={info?.definition ?? ''}
          readOnly={readOnly}
        />
      ) : null}
      {tab === 'relations' && info?.kind === 'relation' ? (
        <RelationLabels
          spaceId={spaceId}
          branchId={branchId}
          slug={detail.slug}
          saved={detail.labels ?? []}
          properties={Object.entries((detail.document as RefModel).properties ?? {}).map(([name, schema]) => ({
            name,
            title: typeof (schema as { title?: unknown }).title === 'string' ? (schema as { title: string }).title : name,
          }))}
          readOnly={readOnly}
        />
      ) : null}
      {tab === 'relations' ? (
        // Tous les types, d'objet comme de relation (ticket 0318d40d).
        <TypeAllowedLinks
          spaceId={spaceId}
          branchId={branchId}
          slug={detail.slug}
          saved={detail.liens_permis ?? NO_ALLOWED_LINKS}
          readOnly={readOnly}
        />
      ) : null}
      {tab === 'relations' ? (
        parsed.ok ? (
          <TypeRelations
            detail={detail}
            catalog={catalog}
            deviations={readDeviations(parsed.model)}
            readOnly={readOnly}
            onChange={onRelations}
            computed={{
              spaceId,
              branchId,
              rules: relationComputed,
              saved: savedRelationComputed,
              problems: [...(detail.computed_problems ?? []), ...saveProblems.filter((p) => p.code.startsWith('computed_')).map((p) => ({ field: p.field, detail: p.detail ?? '' }))],
              onChange: setRelationComputed,
            }}
          />
        ) : (
          <p className="empty-note text-danger">{t('cartoRelationsUnreadable')}</p>
        )
      ) : null}
      {tab === 'producers' ? (
        // Les gabarits des fiches des objets du type (epic bc81f597, ticket 28c8d16b) :
        // enregistrement propre, comme les vues et les présentations.
        <TypeProducers spaceId={spaceId} branchId={branchId} slug={detail.slug} typeTitle={detail.title} readOnly={readOnly} />
      ) : null}
      {tab === 'imports' ? (
        // Une ligne = un objet du type ; fusion seulement (ticket 49952be0). Sans le
        // droit de modifier, l'onglet se consulte, aucun import n'est possible.
        <ImportsTab
          spaceId={spaceId}
          branchId={branchId}
          name={detail.slug}
          imports={cartoImports(spaceId, branchId, detail.slug)}
          typeTitle={detail.title}
          readOnly={readOnly}
        />
      ) : null}
      {/* Le motif d'un enregistrement bloqué, quel que soit l'onglet : depuis
          « Relations », le bouton grisé restait sans explication (bug 62320c92). */}
      {guard ? (
        <p className="empty-note text-danger" role="alert">
          {guard.kind === 'keys'
              ? t('cartoGuard_keys', { keys: guard.keys })
              : t(`cartoGuard_${guard.kind}`)}
        </p>
      ) : null}
      {tab === 'properties' ? (
      <SchemaEditor
        path={detail.path}
        text={text}
        parsed={parsed}
        readOnly={readOnly}
        onVisual={onVisual}
        onYaml={setText}
        visualTitle={t('cartoProperties')}
        splitId="carto-type-properties"
        picked={picked}
        onPick={pick}
        // Partie droite : onglets « Inspecteur » et « YAML » (ticket 053d7451).
        inspector={
          parsed.ok ? (
            <TypeInspector
              key={resetId}
              model={parsed.model}
              saved={saved}
              cats={cats}
              savedCats={detail.categories}
              name={picked}
              readOnly={readOnly}
              refused={saveProblems}
              onApply={(next) => {
                setText(modelText(next.model))
                setCats(next.cats)
                // Une propriété renommée dans l'Inspecteur garde son masquage.
                if (picked && next.name !== picked && hidden.includes(picked)) {
                  setHidden(hidden.map((h) => (h === picked ? next.name : h)))
                }
                // … et ses réglages d'affichage.
                if (picked) setSettings((current) => renamedEntry(current, picked, next.name))
                setPicked(next.name)
              }}
              settings={settings}
              savedSettings={savedSettings}
              onSettings={setSettings}
              hidden={hidden}
              savedHidden={savedHidden}
              onHidden={(property, on) =>
                setHidden(on ? [...hidden.filter((h) => h !== property), property] : hidden.filter((h) => h !== property))
              }
              onInvalid={setInspectorInvalid}
              constraints={constraints}
              savedConstraints={savedConstraints}
              targets={targets.data}
              onConstraint={(property, next) =>
                setConstraints([...constraints.filter((c) => c.property !== property), ...(next ? [next] : [])])
              }
              computed={computed}
              savedComputed={savedComputed}
              computedProblems={[
                ...(detail.computed_problems ?? []),
                ...saveProblems.filter((p) => p.code.startsWith('computed_')).map((p) => ({ field: p.field, detail: p.detail ?? '' })),
              ]}
              onComputed={(property, next) =>
                setComputed([...computed.filter((c) => c.property !== property), ...(next ? [next] : [])])
              }
              exhaustive={{ spaceId, branchId, typeSlug: detail.slug, canCreate: canWriteReferentiels }}
            />
          ) : (
            <p className="empty-note text-danger">{t('pgInspUnreadable')}</p>
          )
        }
        // Les propriétés ajoutées d'abord, celles d'ArchiMate (lecture seule) en
        // dessous (ticket e2b9d7de).
        before={<div className="carto-detail-title">{t('cartoAddedTitle')}</div>}
        after={
          <>
            {/* Sous les propriétés ajoutées, seules rangeables ; les propriétés
                de base ArchiMate, en dessous, n'ont pas de catégorie. */}
            <PropertyCategories value={cats} properties={added} readOnly={readOnly} onChange={setCats} />
            <BaseProperties
              catalog={catalog}
              info={info}
              picked={picked}
              computed={computed}
              onPick={pick}
            />
          </>
        }
        yamlActions={
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              void navigator.clipboard?.writeText(text)
            }}
          >
            {t('cartoCopy')}
          </button>
        }
      />
      ) : null}
      {/* Plus de bloc « Liens vers les référentiels » (ticket 1a0b1abb) : la contrainte
          d'une propriété se règle dans l'Inspecteur, avec le type. */}
    </>
  )
}

function ArchimateBand({ info, archimate, title }: { info: ArchimateTypeInfo | undefined; archimate: string; title: string }) {
  const { t } = useTranslation()
  return (
    <section className="panel carto-band" aria-label={t('cartoFilterArchimate')}>
      <span className="carto-filter-label">{t('cartoFilterArchimate')}</span>
      <span className="pill carto-band-type">
        {info ? <ArchimateIcon svg={info.icon} /> : null}
        {archimate} · {info?.label ?? archimate}
      </span>
      <span aria-hidden="true">›</span>
      <span className="carto-layer-chip">{title}</span>
      <span className="muted carto-band-note">{t('cartoBandNote', { type: info?.label ?? archimate })}</span>
    </section>
  )
}

function BaseProperties({
  catalog,
  info,
  picked,
  computed,
  onPick,
}: {
  catalog: CartoCatalog
  info: ArchimateTypeInfo | undefined
  picked: string | null
  computed: CartoComputed[]
  onPick: (name: string) => void
}) {
  const { t } = useTranslation()
  // Une relation porte aussi ses deux extrémités, `source` et `cible`, champs de
  // chaque objet comme `cle` et `nom` (bug c5cf543c : un type Flow ne les montrait
  // pas). Elles se choisissent sur l'objet ; les types reliables, dans « Relations ».
  const base =
    info?.kind === 'relation'
      ? [...catalog.base, { name: 'source', type: 'string', required: true }, { name: 'cible', type: 'string', required: true }]
      : catalog.base
  return (
    <div className="stack carto-base">
      <div className="panel carto-base-panel">
        <div className="carto-detail-title">{t('cartoBaseTitle')}</div>
        <table className="table">
          <tbody>
            {base.map((b) => {
              // `cle`, `nom`, `documentation` : la ligne ouvre leur calcul dans
              // l'Inspecteur (ticket 3846b80d) ; `source` et `cible` restent figées.
              const pickable = BASE_FIELDS.includes(b.name)
              return (
              <tr
                key={b.name}
                className={`${pickable ? 'row-clickable' : ''}${picked === b.name ? ' selected' : ''}`}
                tabIndex={pickable ? 0 : undefined}
                onClick={pickable ? () => onPick(b.name) : undefined}
                onKeyDown={pickable ? (e) => e.key === 'Enter' && onPick(b.name) : undefined}
                aria-selected={pickable ? picked === b.name : undefined}
              >
                <td className="mono">
                  <span aria-label={t('cartoLocked')} title={t('cartoLocked')}>
                    {'🔒'}
                  </span>{' '}
                  {b.name}
                  {computed.some((c) => c.property === b.name) ? (
                    <span className="pill carto-computed-badge">{t('pgComputedBadge')}</span>
                  ) : null}
                </td>
                <td>
                  <span className="pill">{b.type}</span>
                </td>
                <td className="muted">{t(`cartoBaseRole_${b.name}`)}</td>
              </tr>
              )
            })}
            {(info?.attributes ?? []).map((a) => (
              <tr key={a.name}>
                <td className="mono">
                  <span aria-label={t('cartoLocked')} title={t('cartoLocked')}>
                    {'🔒'}
                  </span>{' '}
                  {a.name}
                </td>
                <td>
                  <span className="pill">{a.type}</span>
                </td>
                <td className="muted">
                  {a.label}
                  {a.values.length > 0 ? ` : ${a.values.map((v) => v.label).join(', ')}` : ''}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function DeleteType({ objects, busy, onDelete }: { objects: number; busy: boolean; onDelete: () => void }) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  const refused = objects > 0 ? t('cartoDeleteInUse', { count: objects }) : undefined
  return (
    <span className="row carto-delete" role="group" aria-label={t('cartoDelete')}>
      {confirming ? (
        <>
          <span>{t('cartoDeleteConfirm')}</span>
          <BusyButton type="button" className="btn btn-danger" busy={busy} busyText={t('cartoDeleteBusy')} onClick={onDelete}>
            {t('cartoDeleteYes')}
          </BusyButton>
          <button type="button" className="btn" onClick={() => setConfirming(false)}>
            {t('cancelEdit')}
          </button>
        </>
      ) : (
        <button type="button" className="btn" disabled={objects > 0} title={refused} onClick={() => setConfirming(true)}>
          {t('cartoDelete')}
        </button>
      )}
      {refused && !confirming ? <span className="muted small carto-delete-note">{refused}</span> : null}
    </span>
  )
}
