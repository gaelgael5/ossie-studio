import { Suspense, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { objectProblemLine } from './problemLine'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { BackLink, OriginLink, useOrigin, withOrigin } from '../navigation/origin'
import { api } from '../apiClient'
import type { ConditionState } from '../apiClient'
import { type HistorySource, HistoryBlock } from './ValueHistory'
import type {
  ArchimateTypeInfo,
  CartoCatalog,
  CartoCategories,
  CartoObjectDetail,
  CartoObjectReferentielLink,
  CartoObjectSummary,
  CartoRelationSide,
  CartoTypeSummary,
} from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { MarkdownView } from '../components/MarkdownView'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { sameFormValue, useFormEdits } from '../formEdits'
import { CREATE, DELETE, UPDATE, cartoKind, useKindRights } from '../kindRights'
import { asciiLower } from '../slug'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { ArchimateIcon } from './ArchimateIcon'
import { GeneratedKeyField } from './GeneratedKey'
import { RelationRulePanel } from './RelationRulePanel'
import { FoldedProperties, isEmpty, missingRequired, propertyNames } from './FoldedProperties'
import type { Props } from './FoldedProperties'
import { ReferentielFields, linkedProperties, useLinkChoices } from './ReferentielFields'
import { useCartoDisplay } from './ValueDisplay'
import { DisplayIcons } from '../propertyGrid/display'
import { longDate } from './dates'
import { cartoModelPath } from './ModelsTab'
import { NewDecisionDialog } from './DecisionDialogs'
import { cartoDecisionPath } from './DecisionsTab'
import { acceptsDetail, detailChoices } from './detailStandards'
import { NewProcessDialog } from './ProcessDialogs'
import { NewSequenceDialog } from './SequenceDialogs'
import { SEQUENCE_INVALIDATED, cartoSequencePath } from './SequencesTab'
import { DetailDocumentsSection, DocumentDescription } from './DetailDocumentsSection'
import type { DetailKind } from './DetailDocumentsSection'
import { cartoProcessPath } from './ProcessesTab'
import { NEW_COPY_PARAM, NEW_TYPE_PARAM, OBJECTS_PATH, cartoObjectPath, newObjectPath, objectsListPath } from './ObjectsTab'
import { isFicheForbidden, useFicheGuard, useFicheRefused } from './ficheAccess'
import { RelationTypeDiagram, relationTypesOf } from './RelationTypeDiagram'
import { RelateDialog, keyFromName } from './RelateDialog'
import type { RelateSource } from './RelateDialog'
import { IconButton } from '../components/IconButton'
import { RelationChevrons, withoutPresented } from './RelationChevrons'
import { RelationTable } from './RelationTable'
import { RelationTree } from './RelationTree'
import { RelationCapabilities } from './RelationCapabilities'
import { RelationTreemap } from './RelationTreemap'
import { ObjectViews } from './TypeViews'
import { VIEW_FORMATS } from './viewFormats'
import { objectColor } from '../propertyGrid/controls'
import { lazyChunk } from '../lazyChunk'
import { WikiHelp } from '../components/WikiHelp'
import { AddToThemesEntry, useCanEditThemes } from '../themes/AddToThemesDialog'
import { useThemesRefresh } from '../themes/dialogs'
import { useCompanionSelection } from '../companion/CompanionProvider'
import { type RemarkProperty, useRemarkTarget } from '../remarks/RemarksProvider'
import { RemarksBadge } from '../remarks/RemarksBadge'
import { RemarkDot } from '../remarks/RemarkDot'
import { ObjectDefinitionsSection } from '../definitions/DefinitionObjects'
import { THEMES_QUERY, THEME_PARAM, themePath } from '../themes/paths'
import { ImportedLine } from './ImportedBadge'
import { OBJECT_LINKS_KEY, ObjectLinksSection } from './ObjectLinks'
import { ObjectTagsSection } from './ObjectTagsSection'
import { OwnedContractsSection, useOwnedContracts } from './ObjectContracts'
import { ReferencingColumnsPanel, useReferencingColumns } from '../contrats/ReferencingColumns'
import { ObjectLockButton, lockHint } from './ObjectLock'

// Fiche d'un objet de cartographie (ticket 6f71bcba), pour un objet existant
// (/cartographie/objets/<clé>) ou à créer (/cartographie/objets/nouveau) :
// identité (clé et type figés après la création), documentation rédigée avec
// BlockNote comme la description d'un asset en Curation, propriétés tirées du
// schéma du type (les facultatives vides repliées), relations en lecture seule
// (une relation se modifie dans sa propre fiche), fichier et dates tirées de Git.

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

const EDITOR_ID = 'carto-object'
// Onglet de la fiche (Gael, 15/12/2026) : « Propriétés » par défaut ; `?onglet=references`
// garde « Références » ouvert au retour d'un modèle, d'une séquence ou d'un contrat.
const TAB_PARAM = 'onglet'
const REFERENCES_TAB = 'references'
const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/
// Codes des problèmes du serveur → messages des champs du formulaire (Référentiels).
const FIELD_CODES: Record<string, string> = {
  property_required: 'value_required',
  property_unknown: 'value_unknown_property',
  property_invalid: 'other',
}

function same(a: unknown, b: unknown): boolean {
  return (isEmpty(a) && isEmpty(b)) || JSON.stringify(a) === JSON.stringify(b)
}

export function CartoObjectPage() {
  const ws = useWorkspace()
  // La fiche d'un objet : son type et sa clé (ticket 421832ee, une clé n'est unique que
  // dans son type) ; sans eux, un nouvel objet.
  const { type = '', key = '' } = useParams()
  // L'objet affiché accompagne les messages au compagnon (volet, ticket 39c6c26c).
  useCompanionSelection(type && key ? { type, key } : null)
  const objectRef = type && key ? `${type}/${key}` : ''
  // « Nouveau » ou « Dupliquer » depuis une fiche en création : une autre adresse de
  // création, une fiche neuve (sans quoi l'état de la précédente resterait).
  const { search } = useLocation()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return (
    <UnsavedProvider>
      <ObjectScreen key={objectRef || `new${search}`} spaceId={ws.spaceId} branchId={ws.branchId} objectRef={objectRef} />
    </UnsavedProvider>
  )
}

function ObjectScreen({ spaceId, branchId, objectRef }: { spaceId: string; branchId: string; objectRef: string }) {
  const { t } = useTranslation()
  const isNew = objectRef === ''
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
  // « Dupliquer » (Gael, 07/12/2026) : la création part du contenu de cet objet.
  const [searchParams] = useSearchParams()
  const copyRef = isNew ? searchParams.get(NEW_COPY_PARAM) : null
  const copySource = useQuery({
    queryKey: ['carto-object', spaceId, branchId, copyRef],
    queryFn: () => api.getCartoObject(spaceId, branchId, copyRef!),
    enabled: copyRef !== null,
    retry: false,
  })
  const detail = useQuery({
    queryKey: ['carto-object', spaceId, branchId, objectRef],
    queryFn: () => api.getCartoObject(spaceId, branchId, objectRef),
    enabled: !isNew,
    // Un refus de droit ne change pas en réessayant : le toast part sans les secondes
    // d'attente des nouvelles tentatives par défaut.
    retry: (count, error) => !isFicheForbidden(error) && count < 3,
  })
  // Les liens (contrats, datasets, documentation) partent avec la fiche, pas après elle :
  // la section ne s'affiche qu'une fois la fiche lue, et sa requête attendait jusque-là
  // (Gael, 19/12/2026 : « le contrat arrive assez longtemps après »). Même clé que la
  // section, qui trouve la réponse déjà là ; un refus reste celui de la fiche.
  useQuery({
    queryKey: [OBJECT_LINKS_KEY, spaceId, branchId, objectRef],
    queryFn: () => api.getCartoObjectLinks(spaceId, branchId, objectRef),
    enabled: !isNew,
    retry: false,
  })
  const forbidden = isFicheForbidden(detail.error)
  useRefusedFicheExit(forbidden, objectRef)
  // L'objet est la cible de l'onglet « Remarques » (epic « Remarques », ticket 1) : son
  // fichier, et les propriétés qu'une remarque peut viser par leur chemin dans ce fichier.
  useRemarkTarget(
    detail.data
      ? {
          spaceId,
          branchId,
          path: detail.data.path,
          title: detail.data.name || detail.data.key,
          properties: remarkProperties(detail.data.schema, t('cartoName'), t('cartoDocumentation')),
        }
      : null,
  )
  const openedType = types.data?.types.find((ty) => ty.slug === detail.data?.type)
  useOpenedDocument(
    spaceId,
    detail.data && types.data
      ? {
          documentType: 'carto_objet',
          name: detail.data.name || detail.data.key,
          url: cartoObjectPath(objectRef),
          context: openedType?.title ?? detail.data.type,
        }
      : null,
  )
  const errors = [catalog.error, types.error, objects.error, forbidden ? null : detail.error, copySource.error].flatMap((e) =>
    e ? errorMessages(t, e) : [],
  )
  const ready =
    catalog.data && types.data && objects.data && (isNew ? copyRef === null || copySource.data : detail.data)
  // Droits par type (ticket e33f145d) : créer, modifier, supprimer suivent le type de
  // l'objet (ou de la relation) ; sans réglage par type, c'est `cartographie:write`.
  const can = useKindRights(spaceId)
  const relationArchimate = new Set((catalog.data?.types ?? []).filter((ty) => ty.kind === 'relation').map((ty) => ty.name))
  const spaceTypes = types.data?.types ?? []
  const kind = detail.data ? cartoKind(detail.data.type, Boolean(detail.data.ends)) : ''
  const rights: ObjectRights = {
    canCreateType: (slug) => can(cartoKind(slug, false), CREATE),
    canDelete: kind !== '' && can(kind, DELETE),
    canRelate: spaceTypes.some((ty) => relationArchimate.has(ty.archimate) && can(cartoKind(ty.slug, true), CREATE)),
  }
  const writable = isNew
    ? spaceTypes.some((ty) => !relationArchimate.has(ty.archimate) && rights.canCreateType(ty.slug))
    : kind !== '' && can(kind, UPDATE)
  const canWrite = writable
  // Fiche refusée (ticket 11e4a372) : rien n'est rendu, l'effet ci-dessus repart aussitôt.
  if (forbidden) return <main className="stack" />
  return (
    <main className="stack">
      <ErrorList messages={errors} />
      {!ready && errors.length === 0 ? <p className="muted">{t('loading')}</p> : null}
      {detail.error ? (
        <BackLink to={objectsListPath()} className="btn btn-sm">
          {t('cartoBackToObjects')}
        </BackLink>
      ) : null}
      {ready ? (
        <ObjectEditor
          // Bug C10 : la clé ne suit plus le contenu de l'objet lu. Une relecture remontait
          // l'éditeur : la saisie en cours était perdue et la fiche repassait en lecture.
          // L'éditeur garde désormais les seules modifications de la personne (`useFormEdits`).
          key={detail.data ? detail.data.ref : 'new'}
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog.data}
          types={types.data.types}
          objects={objects.data.objects}
          detail={detail.data ?? null}
          copyOf={copySource.data ?? null}
          // Sans droit d'écrire (droit « modifier » sur le type, ticket e33f145d) : boutons
          // masqués (inchangé). Objet verrouillé (par son type, ticket 77515264 ; par sa fiche
          // ou une extrémité, ticket fb3e6ee5) : les boutons restent affichés, désactivés,
          // avec la raison au survol. Deux props distinctes : fusionner les deux cas cacherait
          // la raison du verrou.
          readOnly={!canWrite}
          lockedHint={canWrite ? lockHint(t, detail.data ?? null) : null}
          rights={rights}
        />
      ) : null}
    </main>
  )
}

/** Fiche refusée par le serveur (ticket 11e4a372) : toast, puis retour à l'écran d'où l'on
 * vient ; ouverte par une adresse directe (aucun écran avant dans l'application), la liste
 * du type. Une seule fois par fiche (`done`) : un double effet de développement reviendrait
 * sinon deux pas en arrière. */
function useRefusedFicheExit(forbidden: boolean, objectRef: string) {
  const navigate = useNavigate()
  const location = useLocation()
  const refused = useFicheRefused()
  const done = useRef(false)
  useEffect(() => {
    if (!forbidden || done.current) return
    done.current = true
    refused()
    if (location.key !== 'default') navigate(-1)
    else navigate(`${OBJECTS_PATH}?type=${encodeURIComponent(objectRef.split('/')[0] ?? '')}`, { replace: true })
  }, [forbidden, objectRef, navigate, location.key, refused])
}

/** Ce que les droits par type permettent sur la fiche (ticket e33f145d). */
interface ObjectRights {
  canCreateType: (slug: string) => boolean
  canDelete: boolean
  canRelate: boolean
}
const ALL_RIGHTS: ObjectRights = { canCreateType: () => true, canDelete: true, canRelate: true }

function ObjectEditor({
  spaceId,
  branchId,
  catalog,
  types,
  objects,
  detail,
  readOnly,
  lockedHint,
  rights = ALL_RIGHTS,
  copyOf = null,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  types: CartoTypeSummary[]
  objects: CartoObjectSummary[]
  detail: CartoObjectDetail | null
  /** Pas le droit d'écrire : rien ne se modifie, les boutons sont masqués. */
  readOnly: boolean
  /** Objet verrouillé : la raison, au survol des boutons désactivés ; null : libre. */
  lockedHint: string | null
  rights?: ObjectRights
  /** Création par « Dupliquer » : l'objet dont le contenu préremplit la fiche. */
  copyOf?: CartoObjectDetail | null
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  // D'où l'on vient (fiche d'un objet → fiche d'une relation) : le retour y ramène.
  const location = useLocation()
  const navState = location.state as {
    from?: { ref: string; name: string }
    relateTo?: string
    /** La cible créée elle-même, pour rouvrir la fenêtre sans attendre la liste. */
    relateToObject?: CartoObjectSummary
    /** L'objet vient d'être créé depuis ce thème, mais n'a pas pu y être ajouté. */
    themeFailed?: string
  } | null
  const from = navState?.from
  // Ouvert depuis un autre écran (thème, Documentation — ticket 0a5b6031) : le retour y
  // ramène, y compris après un détour par la fiche d'une relation.
  const origin = useOrigin()
  const [relating, setRelating] = useState(false)
  const isNew = detail === null
  // Une cible créée à la volée depuis « Nouvelle relation » (Gael, 01/12) : la création
  // ne propose que les types que la source peut relier (`relier`), puis revient à la
  // source, où la fenêtre se rouvre avec l'objet créé pour cible (`relateTo`).
  const [searchParams, setSearchParams] = useSearchParams()
  const relateFrom = isNew ? searchParams.get('relier') : null
  const referencesOpen = !isNew && searchParams.get(TAB_PARAM) === REFERENCES_TAB
  const openTab = (references: boolean) => {
    const next = new URLSearchParams(searchParams)
    if (references) next.set(TAB_PARAM, REFERENCES_TAB)
    else next.delete(TAB_PARAM)
    // L'origine (`from`, état de navigation) reste : « Retour » ramène toujours d'où l'on vient.
    setSearchParams(next, { replace: true, state: location.state })
  }
  const ownedContracts = useOwnedContracts(spaceId, branchId, detail?.ref ?? null)
  // Les colonnes de contrats qui référencent l'objet (ticket 682eb892), dans l'onglet « Références ».
  const referencingColumns = useReferencingColumns(spaceId, branchId, 'objet', { ref: detail?.ref })
  // Créé depuis un thème (ticket 628de858) : l'objet est rangé à sa place habituelle, puis
  // ajouté au thème, où l'on revient. Abandonner ne laisse ni objet ni référence.
  const themeSlug = isNew ? searchParams.get(THEME_PARAM) : null
  // Le thème est nommé par son label (déjà lu par l'écran du thème) ; à défaut, son slug.
  const themeOrigin = useQuery({
    queryKey: [THEMES_QUERY, 'theme', spaceId, branchId, themeSlug],
    queryFn: () => api.getTheme(spaceId, branchId, themeSlug!),
    enabled: themeSlug !== null,
    retry: false,
  })
  const themeLabel = themeOrigin.data?.label ?? themeSlug
  const refreshThemes = useThemesRefresh()
  const relateTargets = useQuery({
    queryKey: ['carto-relation-targets', spaceId, branchId, relateFrom],
    queryFn: () => api.listRelationTargets(spaceId, branchId, relateFrom!),
    enabled: relateFrom !== null,
  })
  const [relateTarget, setRelateTarget] = useState<CartoObjectSummary | null>(null)
  const pendingTarget =
    !isNew && navState?.relateTo
      ? objects.find((o) => o.ref === navState.relateTo) ??
        (navState.relateToObject?.ref === navState.relateTo ? navState.relateToObject : undefined)
      : undefined
  useEffect(() => {
    if (!pendingTarget) return
    setRelateTarget(pendingTarget)
    setRelating(true)
    // Consommé une fois : la fiche rechargée ne rouvre pas la fenêtre.
    navigate(`${location.pathname}${location.search}`, { replace: true, state: from ? { from } : null })
  }, [pendingTarget, navigate, location.pathname, location.search, from])
  // Ticket dc564209 (reprise du 30/11) : un objet existant s'ouvre en lecture ;
  // « Modifier l'objet » passe la fiche en édition. Un nouvel objet n'a rien à
  // lire : il est saisi tout de suite. `locked` en lecture vaut pour le nom, la
  // documentation et la propertyGrid ; les relations s'enregistrent à part et
  // gardent `readOnly` (le droit d'écrire).
  const [editing, setEditing] = useState(isNew)
  const viewOnly = readOnly || !editing || lockedHint !== null
  const isRelation = Boolean(detail?.ends)
  const relationArchimate = new Set(catalog.types.filter((ty) => ty.kind === 'relation').map((ty) => ty.name))
  // Une relation se crée en reliant deux objets (ticket « Relations ») : pas ici. Une
  // cible créée à la volée : seuls les types que la source peut relier.
  const reachable = relateTargets.data ? new Set(relateTargets.data.types) : null
  const choosable = types.filter(
    (ty) => !relationArchimate.has(ty.archimate) && (!reachable || reachable.has(ty.slug)) && rights.canCreateType(ty.slug),
  )
  // Type préréglé à la création (Gael, 07/12/2026) : celui de l'objet dupliqué, ou le
  // paramètre `type` (« Nouveau », liste filtrée), s'il fait partie des types proposés.
  const presetType = isNew ? copyOf?.type ?? searchParams.get(NEW_TYPE_PARAM) : null
  const [type, setType] = useState(
    detail?.type ?? (presetType && choosable.some((ty) => ty.slug === presetType) ? presetType : ''),
  )
  // Un seul type proposé (souvent : cible créée depuis « Relier », types reliables) : il
  // est choisi d'office (bug 59039146) ; une fois, la personne peut revenir au choix vide.
  const [typeDefaulted, setTypeDefaulted] = useState(false)
  if (isNew && !typeDefaulted && type === '' && choosable.length === 1 && (!relateFrom || relateTargets.data)) {
    setTypeDefaulted(true)
    setType(choosable[0].slug)
  }
  // Une clé est unique dans son type (ticket 421832ee) : seules celles du type choisi sont prises.
  const takenKeys = new Set(objects.filter((o) => o.type === type).map((o) => o.key))
  // Nom, documentation et propriétés (bug C10, cause commune n° 4, ticket 83b95514) : seules
  // les modifications de la personne sont gardées, par-dessus la dernière lecture de l'objet.
  // Une relecture ne remonte plus la fiche ; un champ non modifié la suit, et « Enregistrer »
  // envoie donc la dernière valeur lue de ce champ, pas celle de l'ouverture. Une création
  // part de valeurs fixées une fois (vide, ou l'objet dupliqué).
  const [blank] = useState(() => ({
    name: copyOf ? t('cartoCopyName', { name: copyOf.name }) : '',
    documentation: copyOf?.documentation ?? '',
    properties: copyOf?.properties ?? ({} as Props),
  }))
  const read = useMemo(
    () => (detail ? { name: detail.name, documentation: detail.documentation, properties: detail.properties } : blank),
    [detail, blank],
  )
  const form = useFormEdits(read)
  const { name, documentation, properties } = form.values
  const setName = (value: string) => form.set('name', value)
  const setDocumentation = (value: string) => form.set('documentation', value)
  const setProperties = (value: Props) => form.set('properties', value)
  // La lecture dont partent les modifications en cours : si l'objet change ailleurs
  // pendant qu'elles attendent, l'écran le dit, avec le moyen de recharger (comme la page
  // d'un type). Sans modification, la fiche suit simplement la lecture.
  const [editedFrom, setEditedFrom] = useState(read)
  if (!form.dirty && editedFrom !== read) setEditedFrom(read)
  // Remonte l'éditeur de la documentation (non contrôlé) quand on recharge.
  const [docRound, setDocRound] = useState(0)
  const reloadFromServer = () => {
    form.discard()
    setEditedFrom(read)
    setDocRound((n) => n + 1)
  }
  // Champs calculés du type (ticket 3846b80d) : « à chaque enregistrement » toujours
  // calculé par le serveur, « une seule fois » à la création. Ces champs ne se
  // saisissent pas : la valeur envoyée serait remplacée.
  const [typeForComputed, setTypeForComputed] = useState<{ property: string; mode: string }[]>([])
  const computedRules = isNew ? typeForComputed : (detail.computed ?? [])
  const locked = new Set(computedRules.filter((c) => isNew || c.mode === 'chaque_enregistrement').map((c) => c.property))
  // Clé saisie à la main ; null : elle suit le nom (création seulement, figée ensuite).
  const [manualKey, setManualKey] = useState<string | null>(null)
  // Identifiant généré (ticket bf0709ed) : un type à règle active ne fait pas saisir la clé,
  // le champ montre l'aperçu de la formule et la création l'envoie vide (calculée par le
  // serveur à l'enregistrement). Lu avec le type (`typeDetail`, plus bas).
  const [generatedKey, setGeneratedKey] = useState(false)
  const key = detail?.key ?? (locked.has('cle') || generatedKey ? '' : manualKey ?? keyFromName(name, takenKeys))
  // Les relations ne se copient pas : chacune est un objet à part, reliant l'original.
  const [opened, setOpened] = useState<string[]>([])
  // Zone d'écriture de la documentation agrandie (« Agrandir », Gael, 07/12/2026).
  const [docTall, setDocTall] = useState(false)
  // La relation dont le panneau de règle est ouvert à droite (ticket 12892431).
  const [pickedRelation, setPickedRelation] = useState<string | null>(null)
  // Un nouvel objet lit son type (schéma et catégories des propriétés) ; un objet
  // existant les reçoit avec sa fiche.
  const typeDetail = useQuery({
    queryKey: ['carto-type', spaceId, branchId, type],
    queryFn: () => api.getCartoType(spaceId, branchId, type),
    enabled: isNew && type !== '',
  })
  // Les propriétés en erreur selon le schéma du type (validation de la fiche).
  const [sheetErrors, setSheetErrors] = useState<Set<string>>(new Set())
  const fetchedComputed = typeDetail.data?.computed
  if (isNew && JSON.stringify(fetchedComputed ?? []) !== JSON.stringify(typeForComputed)) setTypeForComputed(fetchedComputed ?? [])
  const ruleActive = isNew && type !== '' && Boolean(typeDetail.data?.identifiant?.actif)
  if (ruleActive !== generatedKey) setGeneratedKey(ruleActive)
  const rawSchema = (isNew ? typeDetail.data?.object_schema : detail.schema) ?? null
  // Création bloquée par le type (ticket 77515264) : dit, et rien ne s'enregistre.
  const creationBlocked = isNew && Boolean(typeDetail.data?.verrous?.creation_bloquee)
  const schema = rawSchema && locked.size > 0 ? lockedSchema(rawSchema, locked) : rawSchema
  const summary = types.find((ty) => ty.slug === type)
  const archimate = isNew ? summary?.archimate ?? '' : detail.archimate
  const info = catalog.types.find((ty) => ty.name === archimate)
  const typeTitle = isNew ? summary?.title ?? '' : detail.type_title

  const keyError = isNew && !locked.has('cle') && !generatedKey
    ? !key
      ? name.trim()
        ? t('cartoKeyRequired')
        : null
      : !KEY_FORMAT.test(key)
        ? t('cartoKeyFormat')
        : takenKeys.has(key)
          ? t('cartoKeyTaken')
          : null
    : null
  const missing = missingRequired(schema, properties)
  const changed = isNew
    ? 0
    : [name !== detail.name, documentation !== detail.documentation].filter(Boolean).length +
      [...new Set([...Object.keys(properties), ...Object.keys(detail.properties)])].filter(
        (p) => !same(properties[p], detail.properties[p]),
      ).length
  const dirty = isNew ? Boolean(key || name || documentation || Object.keys(properties).length) : changed > 0
  const saveable =
    (Boolean(name.trim()) || locked.has('nom')) &&
    missing.length === 0 &&
    sheetErrors.size === 0 &&
    (!isNew || ((key !== '' || locked.has('cle') || generatedKey) && keyError === null && type !== '')) &&
    !creationBlocked

  const invalidate = () =>
    Promise.all(
      ['carto-objects', 'carto-object', 'carto-types', 'carto-type', 'draft', 'draftChanges'].map((k) =>
        queryClient.invalidateQueries({ queryKey: [k] }),
      ),
    )
  const body = () => ({ name: name.trim(), documentation, properties })
  const save = useMutation({
    mutationFn: async () => {
      const saved = await (isNew
        ? api.createCartoObject(spaceId, branchId, { key, type, ...body() })
        : api.saveCartoObject(spaceId, branchId, detail.ref, body()))
      return saved
    },
    onSuccess: async (saved) => {
      queryClient.setQueryData(['carto-object', spaceId, branchId, saved.ref], saved)
      if (isNew) {
        // Fiche de l'objet créé tout de suite : ni garde « quitter sans
        // enregistrer » (elle relançait la création → objet en double), ni
        // attente des listes et du brouillon, rafraîchis en arrière-plan.
        release()
        if (relateFrom) {
          // Créé pour être relié : retour à la source, la relation s'y poursuit.
          // La cible voyage avec la navigation (Gael, 07/12/2026 : « c'est très long ») :
          // la fenêtre se rouvre aussitôt, sans attendre la relecture de la liste des
          // objets (plus de mille lignes) pour y retrouver l'objet créé.
          navigate(cartoObjectPath(relateFrom), { replace: true, state: { relateTo: saved.ref, relateToObject: summaryOf(saved) } })
        } else if (themeSlug) {
          // Créé depuis un thème : l'objet est enregistré, le thème reçoit sa référence,
          // et l'on y revient. Si l'ajout échoue, l'objet existe : sa fiche s'ouvre et le dit.
          try {
            await api.addThemeReferences(spaceId, branchId, themeSlug, [{ type: 'carto_objet', id: saved.ref }])
            // Ce que toute écriture sur un thème fait relire (thèmes, brouillon, Documentation).
            void refreshThemes()
            navigate(origin?.to ?? themePath(themeSlug), { replace: true })
          } catch {
            navigate(withOrigin(cartoObjectPath(saved.ref), origin?.to), { replace: true, state: { themeFailed: themeLabel ?? themeSlug } })
          }
        } else navigate(cartoObjectPath(saved.ref), { replace: true })
        void invalidate()
        return
      }
      // La fiche repasse en lecture et montre les valeurs enregistrées (comme avant le bug
      // C10) : les modifications sont abandonnées une fois la lecture refaite.
      setEditing(false)
      // Les propriétés vides ouvertes par « + Renseigner » repassent dans la zone repliée
      // (la fiche n'est plus remontée à chaque enregistrement).
      setOpened([])
      await invalidate()
      form.discard()
    },
  })
  const remove = useMutation({
    mutationFn: () => api.deleteCartoObject(spaceId, branchId, detail?.ref ?? ''),
    onSuccess: async () => {
      // Objet supprimé : plus rien à enregistrer, la garde ne retient pas.
      release()
      navigate(origin?.to ?? objectsListPath())
      void invalidate()
    },
  })
  // L'objet a changé ailleurs pendant une modification en cours (pas pendant le retour de
  // notre propre enregistrement, qui relit ce qu'on vient d'envoyer).
  const changedElsewhere = !isNew && editing && form.dirty && !save.isPending && !sameFormValue(read, editedFrom)
  const release = useUnsaved(EDITOR_ID, { label: detail?.name ?? t('cartoNewObjectTitle'), dirty: !viewOnly && dirty, saveable }, () =>
    save.mutateAsync(),
  )
  useSaveShortcut(() => EDITOR_ID)

  const serverProblems =
    save.error instanceof ApiRequestError && Array.isArray(save.error.body.error_args?.problems)
      ? (save.error.body.error_args.problems as { code: string; field: string; detail?: string }[])
      : []
  // Une obligatoire vide est signalée par la fiche elle-même (validation du schéma) :
  // seuls les refus du serveur s'ajoutent sous les champs.
  const fieldProblems: FieldProblems = new Map()
  for (const p of serverProblems) {
    if (p.field && FIELD_CODES[p.code]) fieldProblems.set(p.field, [FIELD_CODES[p.code]])
  }
  const used = detail ? [...detail.relations.outgoing, ...detail.relations.incoming] : []
  const errorCount = new Set([...sheetErrors, ...fieldProblems.keys()]).size
  const color = objectColor(schema, properties)
  // « Ajouter dans un thème » (ticket c3b4d25d) : pour un objet enregistré, hors édition.
  // L'entrée dépend de `themes:write`, pas du droit d'écrire la cartographie.
  const themable = useCanEditThemes(spaceId)
  const themeEntry =
    detail && !editing ? (
      <AddToThemesEntry
        spaceId={spaceId}
        branchId={branchId}
        reference={{ type: 'carto_objet', id: detail.ref }}
        title={detail.name}
      />
    ) : null

  return (
    <>
      <div>
        {/* Retour à gauche du chemin, collé en haut pendant le défilement (Gael). */}
        <div className="carto-object-bar">
          {from ? (
            <>
              <Link to={withOrigin(cartoObjectPath(from.ref), origin?.to)} className="btn btn-sm">
                {`← ${from.name}`}
              </Link>
              <span className="muted small">{t('cartoOpenedFrom')}</span>
            </>
          ) : (
            <BackLink to={objectsListPath()} className="btn btn-sm">
              {t('cartoBackToObjects')}
            </BackLink>
          )}
          <div className="breadcrumb">
            {t('cartoTitle')} › <Link to={objectsListPath()}>{t('cartoTabObjects')}</Link> ›{' '}
            {isNew ? t('cartoNewObjectTitle') : detail.key}
          </div>
        </div>
        {themeSlug ? (
          <p className="info-note" role="status">
            {t('cartoObjectForTheme', { theme: themeLabel })}
          </p>
        ) : null}
        {creationBlocked ? (
          <p className="info-note" role="alert">
            {t('cartoCreationBlockedNote')}
          </p>
        ) : null}
        {detail?.locked ? (
          <p className="info-note" role="status">
            {lockHint(t, detail)}
          </p>
        ) : null}
        {!isNew && navState?.themeFailed ? (
          <p className="info-note" role="alert">
            {t('cartoObjectThemeFailed', { theme: navState.themeFailed })}
          </p>
        ) : null}
        <div className="page-head">
          <div className="carto-object-title">
            <span className="carto-icon-tile carto-icon-tile-lg">
              {info ? <ArchimateIcon svg={info.icon} className="archimate-icon-lg" /> : null}
            </span>
            <div>
              <h1 className="page-title">
                {color ? <span className="pg-object-color" style={{ background: color }} /> : null}{' '}
                {isNew ? name || t('cartoNewObjectTitle') : name || detail.name}
              </h1>
              <div className="carto-type-head">
                {key ? <span className="pill carto-key">{key}</span> : null}
                {typeTitle ? <span className="carto-layer-chip">{typeTitle}</span> : null}
                {info ? <span className="muted">{t('cartoTypeBasedOn', { type: info.label })}</span> : null}
                {detail?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
                {detail?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
                <ImportedLine imports={detail?.imported_by} />
                {/* Les remarques ouvertes de l'objet (epic « Remarques », ticket 2). */}
                {!isNew ? <RemarksBadge path={detail?.path} /> : null}
                {detail?.locked ? (
                  <span className="badge badge-muted" title={lockHint(t, detail) ?? undefined}>
                    🔒 {t('cartoObjectLockedBadge')}
                  </span>
                ) : null}
                {/* Ticket ba275df4 : l'aide de la fiche, visible aussi en lecture seule. */}
                <WikiHelp topic="cartoObject" className="btn btn-sm" />
              </div>
            </div>
          </div>
          {!readOnly ? (
            <div className="page-actions">
              {editing && (changed > 0 || errorCount > 0) ? (
                <span className="carto-changed">
                  {[
                    changed > 0 ? t('pgChanges', { count: changed }) : '',
                    errorCount > 0 ? t('pgErrors', { count: errorCount }) : '',
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              ) : null}
              {themeEntry}
              {!isNew && !editing ? (
                // Le crayon « Modifier l'objet » en tête, à côté de Supprimer (Gael, 01/12) :
                // dans le bloc Propriétés, on ne le trouvait pas.
                <IconButton
                  icon="edit"
                  label={t('cartoEditObject')}
                  disabled={lockedHint !== null}
                  tooltip={lockedHint ?? undefined}
                  onClick={() => {
                    // On modifie les propriétés : leur onglet s'ouvre.
                    setEditing(true)
                    if (referencesOpen) openTab(false)
                  }}
                />
              ) : null}
              {!isNew && !editing && rights.canDelete ? (
                <DeleteObject
                  used={used.length + (detail.models?.length ?? 0)}
                  busy={remove.isPending}
                  lockedHint={lockedHint}
                  onDelete={() => remove.mutate()}
                />
              ) : null}
              {/* « Dupliquer » et « Nouveau » (Gael, 07/12/2026) : la fiche de création, avec
                  le contenu de cet objet ou vide, du même type. Pas pour une relation, qui
                  se crée en reliant deux objets. */}
              {!isNew && !editing && !isRelation && rights.canCreateType(detail.type) ? (
                <>
                  <Link to={newObjectPath(detail.type, detail.ref)} className="btn">
                    {t('cartoDuplicateObject')}
                  </Link>
                  <Link to={newObjectPath(detail.type)} className="btn">
                    {t('cartoNewSameType')}
                  </Link>
                </>
              ) : null}
              {/* Le verrou de fiche (ticket fb3e6ee5) : seul geste permis sur un objet verrouillé. */}
              {!isNew && !editing ? <ObjectLockButton spaceId={spaceId} branchId={branchId} detail={detail} /> : null}
              {editing ? (
                <>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      if (isNew) {
                        // Annuler est un choix explicite : pas de question en sortant. Ouvert
                        // depuis un autre écran (un thème), on y revient.
                        release()
                        navigate(origin?.to ?? objectsListPath())
                        return
                      }
                      form.discard()
                      setOpened([])
                      save.reset()
                      setEditing(false)
                    }}
                  >
                    {t('refCancel')}
                  </button>
                  <BusyButton
                    type="button"
                    className="btn btn-primary"
                    busy={save.isPending}
                    busyText={t('refSaveBusy')}
                    disabled={!dirty || !saveable}
                    onClick={() => save.mutate()}
                  >
                    {isNew ? t('cartoCreateObject') : t('refSave')}
                  </BusyButton>
                </>
              ) : null}
            </div>
          ) : themable && themeEntry ? (
            // En lecture seule sur la cartographie, on range encore l'objet dans un thème.
            <div className="page-actions">{themeEntry}</div>
          ) : null}
        </div>
      </div>
      {isRelation && detail?.ends ? (
        <RelationBand catalog={catalog} detail={detail} properties={properties} />
      ) : null}
      {changedElsewhere ? (
        <div className="notice row" role="status">
          <span>{t('cartoObjectChangedElsewhere')}</span>
          <button type="button" className="btn btn-sm" onClick={reloadFromServer}>
            {t('cartoTypeReload')}
          </button>
        </div>
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      {detail && detail.problems.length > 0 ? (
        <ErrorList messages={detail.problems.map((p) => objectProblemLine(t, p))} />
      ) : null}
      {(() => {
        const identityBlock = (
          <>
          <section className="panel carto-section" aria-label={t('cartoIdentity')}>
            <h2 className="carto-detail-title">{t('cartoIdentity')}</h2>
            {/* Le nom d'abord : la clé s'en déduit (ticket 62a8c315). */}
            <div className="field">
              <div className="remark-label-row">
                <label className="field-label" htmlFor="carto-object-name">
                  {t('cartoName')} <span className="text-danger">*</span>
                </label>
                {!isNew ? <RemarkDot path="nom" label={t('cartoName')} /> : null}
              </div>
              <input
                id="carto-object-name"
                className="input"
                value={name}
                readOnly={viewOnly || locked.has('nom')}
                placeholder={locked.has('nom') ? t('cartoComputedValue') : undefined}
                onChange={(e) => setName(e.target.value)}
              />
              {locked.has('nom') ? <span className="field-hint">{t('cartoComputedHint')}</span> : null}
            </div>
            {/* En lecture, ni la clé ni le type (Gael, 14/12/2026, ticket 4cf88d94) : le badge
                sous le titre et le fil d'Ariane les donnent déjà. Une création les garde, il
                faut les saisir. */}
            {isNew || !viewOnly ? (
            <>
            <div className="form-grid">
              <div className="field">
                <label className="field-label" htmlFor="carto-object-key">
                  {t('cartoKey')} {!isNew || generatedKey ? '🔒' : null}
                </label>
                {generatedKey ? (
                  <GeneratedKeyField
                    id="carto-object-key"
                    spaceId={spaceId}
                    branchId={branchId}
                    typeSlug={type}
                    draft={{ name: name.trim(), documentation, properties }}
                  />
                ) : (
                  <>
                    <input
                      id="carto-object-key"
                      className="input mono"
                      value={key}
                      disabled={!isNew || readOnly || locked.has('cle')}
                      placeholder={isNew ? (locked.has('cle') ? t('cartoComputedValue') : 'APP-BOUTIQUE') : undefined}
                      onChange={(e) => setManualKey(e.target.value.toUpperCase())}
                    />
                    {keyError ? <span className="field-error">{keyError}</span> : null}
                    <span className="field-hint">{isNew ? t('cartoKeyHintNew') : t('cartoKeyHint')}</span>
                  </>
                )}
              </div>
            </div>
            <div className="form-grid">
              <div className="field">
                <label className="field-label" htmlFor="carto-object-type">
                  {t('cartoObjectType')} {!isNew ? '🔒' : null}
                </label>
                {isNew ? (
                  <select
                    id="carto-object-type"
                    className="select"
                    value={type}
                    disabled={readOnly}
                    onChange={(e) => {
                      setType(e.target.value)
                      setProperties({})
                      setOpened([])
                    }}
                  >
                    <option value="">{t('cartoChooseObjectType')}</option>
                    {choosable.map((ty) => (
                      <option key={ty.slug} value={ty.slug}>
                        {ty.title}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input id="carto-object-type" className="input" value={detail.type_title} disabled />
                )}
                <span className="field-hint">{t('cartoTypeHint')}</span>
                {relateFrom ? (
                  <span className="field-hint">
                    {choosable.length === 0 && relateTargets.data
                      ? t('cartoNewTargetNoType', { name: from?.name ?? relateFrom })
                      : t('cartoNewTargetHint', { name: from?.name ?? relateFrom })}
                  </span>
                ) : null}
              </div>
            </div>
            </>
            ) : null}
            <div className="field">
              <div className="row carto-doc-head">
                <span className="remark-label-row">
                  <span className="field-label">{t('cartoDocumentation')}</span>
                  {!isNew ? <RemarkDot path="documentation" label={t('cartoDocumentation')} /> : null}
                </span>
                {!isNew && documentation !== detail.documentation ? (
                  <span className="carto-changed">{t('cartoDocChanged')}</span>
                ) : null}
              </div>
              {/* La documentation se rédige dans le champ (Gael, 07/12/2026), plus dans une
                  fenêtre à part : trois lignes de plus que la lecture, et « Agrandir » pour
                  une zone d'écriture haute. Monté à l'entrée en édition, l'éditeur repart du
                  texte enregistré quand on annule (il est démonté en repassant en lecture). */}
              {!viewOnly && !locked.has('documentation') ? (
                <>
                  <div
                    className={`carto-doc carto-doc-editor${docTall ? ' carto-doc-editor-tall' : ''}${
                      !isNew && documentation !== detail.documentation ? ' carto-doc-changed' : ''
                    }`}
                  >
                    <Suspense fallback={<p className="muted">{t('loading')}</p>}>
                      <MarkdownEditor
                        // Non contrôlé : remonté quand la documentation lue change sans avoir
                        // été modifiée ici, ou quand on recharge la version du serveur.
                        key={`${docRound}:${form.base('documentation')}`}
                        initial={documentation}
                        label={t('cartoDocumentation')}
                        fill
                        onReady={() => undefined}
                        onChange={setDocumentation}
                      />
                    </Suspense>
                  </div>
                  <div className="row">
                    <button type="button" className="btn btn-sm" aria-pressed={docTall} onClick={() => setDocTall((v) => !v)}>
                      {docTall ? t('cartoDocShrink') : t('cartoDocExpand')}
                    </button>
                  </div>
                </>
              ) : (
                <div className={`carto-doc${!isNew && documentation !== detail.documentation ? ' carto-doc-changed' : ''}`}>
                  {documentation ? (
                    <MarkdownView markdown={documentation} label={t('cartoDocumentation')} />
                  ) : (
                    <p className="muted">{t('cartoDocEmpty')}</p>
                  )}
                </div>
              )}
              {locked.has('documentation') ? <span className="field-hint">{t('cartoComputedHint')}</span> : null}
            </div>
          </section>
          </>
        )
        const propertiesBlock = (
          <PropertiesSection
            spaceId={spaceId}
            branchId={branchId}
            detailLinks={detail?.referentiel_links ?? []}
            schema={schema}
            computed={locked}
            typeSlug={type}
            typeTitle={typeTitle}
            properties={properties}
            saved={detail?.properties ?? {}}
            opened={opened}
            readOnly={viewOnly}
            problems={fieldProblems}
            missing={missing}
            categories={(isNew ? typeDetail.data?.categories : detail.categories) ?? null}
            settings={(isNew ? typeDetail.data?.proprietes : detail.proprietes) ?? undefined}
            icons={(isNew ? typeDetail.data?.icones : detail.icones) ?? undefined}
            base={{ cle: key, nom: name, documentation }}
            conditions={isNew ? null : (detail?.conditions ?? null)}
            history={!isNew && detail ? { spaceId, branchId, ref: detail.ref } : undefined}
            categoriesPending={isNew && type !== '' && typeDetail.isPending}
            onErrors={setSheetErrors}
            onChange={setProperties}
            onOpen={(p) => setOpened((list) => [...list, p])}
          />
        )
        // L'historique des valeurs (ticket be3eddbc) : sous les propriétés (et sous les
        // présentations et vues des relations), replié, chargé au dépliage.
        const historyBlock =
          !isNew && detail ? (
            <HistoryBlock
              source={{ spaceId, branchId, ref: detail.ref }}
              schema={schema}
              settings={detail.proprietes ?? undefined}
            />
          ) : null
        // Onglet « Références » (Gael, 15/12/2026) : séquences, modèles, processus, décisions
        // — rangés auparavant dans la colonne de droite — et les contrats dont l'objet est le
        // propriétaire, puis les colonnes de contrats qui le référencent (ticket 682eb892). Les
        // sections de détail suivent `x-details` du type, une par standard accepté (tickets 2b16e67b et 2e089666) ; les autres paraissent s'il y a des documents.
        const referenceSections = detail
          ? [
              acceptsDetail(detail, 'sequence') ? (
                <SequenceDetailSection key="sequence" spaceId={spaceId} branchId={branchId} detail={detail} objects={objects} readOnly={readOnly} />
              ) : null,
              (detail.sequences_citing?.length ?? 0) > 0 ? (
                <SequencesCitingSection key="citing" sequences={detail.sequences_citing ?? []} />
              ) : null,
              (detail.models?.length ?? 0) > 0 ? <ModelsSection key="models" models={detail.models} objectKey={detail.key} /> : null,
              acceptsDetail(detail, 'bpmn') ? (
                <BpmnDetailSection key="bpmn" spaceId={spaceId} branchId={branchId} detail={detail} objects={objects} readOnly={readOnly} />
              ) : null,
              acceptsDetail(detail, 'dmn') ? (
                <DmnDetailSection key="dmn" spaceId={spaceId} branchId={branchId} detail={detail} objects={objects} readOnly={readOnly} />
              ) : null,
              ownedContracts.length > 0 ? <OwnedContractsSection key="contracts" contracts={ownedContracts} /> : null,
              referencingColumns.length > 0 ? <ReferencingColumnsPanel key="columns" columns={referencingColumns} /> : null,
            ].filter((section) => section !== null)
          : []
        const referenceCount = detail
          ? (detail.sequences?.length ?? 0) +
            (detail.sequences_citing?.length ?? 0) +
            (detail.models?.length ?? 0) +
            (detail.processes?.length ?? 0) +
            (detail.decisions?.length ?? 0) +
            ownedContracts.length +
            referencingColumns.length
          : 0
        // Une création n'a encore aucune référence : les propriétés seules, sans onglets.
        const sheetBlock = isNew ? (
          propertiesBlock
        ) : (
          <>
            <div className="tabs carto-object-tabs" role="tablist" aria-label={t('cartoObjectTabs')}>
              <button
                type="button"
                role="tab"
                aria-selected={!referencesOpen}
                className={`tab${!referencesOpen ? ' active' : ''}`}
                onClick={() => openTab(false)}
              >
                {t('cartoObjectTabProperties')}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={referencesOpen}
                className={`tab${referencesOpen ? ' active' : ''}`}
                onClick={() => openTab(true)}
              >
                {t('cartoObjectTabReferences')} · {referenceCount}
              </button>
            </div>
            <div
              className="stack"
              role="tabpanel"
              aria-label={referencesOpen ? t('cartoObjectTabReferences') : t('cartoObjectTabProperties')}
            >
              {referencesOpen ? (
                referenceSections.length > 0 ? (
                  referenceSections
                ) : (
                  <p className="muted">{t('cartoObjectReferencesNone')}</p>
                )
              ) : (
                <>
                  {propertiesBlock}
                  {historyBlock}
                </>
              )}
            </div>
          </>
        )
        const relationsBlock = (
          <>
          {detail ? (
            <RelationsSection
              catalog={catalog}
              detail={withoutPresented(detail)}
              onRelate={readOnly || !rights.canRelate ? null : () => setRelating(true)}
              lockedHint={lockedHint}
              picked={pickedRelation}
              onPick={setPickedRelation}
            />
          ) : null}
          </>
        )
        const sideBlocks = (
          <>
          {/* Tags gouvernés (ticket 77a27410) : posés hors du mode édition, comme sur un contrat. */}
          {detail ? <ObjectTagsSection spaceId={spaceId} branchId={branchId} objectRef={detail.ref} readOnly={readOnly} lockedHint={lockedHint} /> : null}
          {/* Liens vers un contrat, un dataset ou une page (ticket 0318d40d) : rangés hors du
              fichier de l'objet, donc modifiables même verrouillé (pas de `lockedHint`). */}
          {detail ? <ObjectLinksSection spaceId={spaceId} branchId={branchId} objectRef={detail.ref} readOnly={readOnly} locked={lockedHint !== null} /> : null}
          {detail && pickedRelation ? (
            (() => {
              const side = [...detail.relations.outgoing, ...detail.relations.incoming].find((r) => r.ref === pickedRelation)
              return side ? (
                <RelationRulePanel
                  key={side.ref}
                  spaceId={spaceId}
                  branchId={branchId}
                  relation={side}
                  readOnly={readOnly}
                  lockedHint={lockedHint}
                  onClose={() => setPickedRelation(null)}
                />
              ) : null
            })()
          ) : null}
          {/* Les définitions qui citent l'objet (ticket 8b25f7c6) : avec `definitions:read`, s'il y en a. */}
          {detail ? <ObjectDefinitionsSection spaceId={spaceId} branchId={branchId} objectRef={detail.ref} /> : null}
          {isRelation && detail ? <RuleSection catalog={catalog} detail={detail} /> : null}
          <FileSection detail={detail} typeSlug={type} keyValue={key} />
          {/* Le dernier bloc, replié (Gael, 13/12/2026 : « le bloc de warning est beaucoup trop
              gros, tu le descends en tout dernier bloc et tu fais un bloc collapsable ») : la
              phrase dit pourquoi Supprimer est grisé, la liste des relations se déplie. */}
          {detail && used.length > 0 ? (
            <details className="carto-in-use" role="note">
              <summary>{t(isRelation ? 'cartoInUseRelation' : 'cartoInUse', { count: used.length })}</summary>
              <p className="mono small">{used.map((r) => r.key).join(', ')}</p>
            </details>
          ) : null}
          </>
        )
        // Présentations réglées dans le type (ticket 2db5c355) : un bandeau sous
        // l'identité, sur toute la largeur (Gael : « peut aller jusqu'au bout à droite »).
        const bands = detail?.presentations ?? []
        // Vues des relations (ticket 9dcdab3d) : sous les présentations, sur toute la
        // largeur ; seuls les formats connus de l'écran.
        const hasViews = (detail?.vues ?? []).some((v) => VIEW_FORMATS[v.format])
        return (bands.length > 0 || hasViews) && detail ? (
          <div className="carto-object-layout">
            <div className="stack">{identityBlock}</div>
            <div className="stack">{relationsBlock}</div>
            <div className="stack carto-object-band">
              {bands.map((p, i) =>
                // Le format choisi dans le type : chevrons, tableau (ticket af5d4f3e) ou
                // arbre (ticket 1b8195c5).
                p.format === 'tableau' ? (
                  <RelationTable key={`${i}-${p.relation}-${p.sens}`} detail={detail} presentation={p} />
                ) : p.format === 'arbre' ? (
                  <RelationTree key={`${i}-${p.relation}-${p.sens}`} detail={detail} presentation={p} />
                ) : p.format === 'capacites' ? (
                  <RelationCapabilities key={`${i}-${p.relation}-${p.sens}`} detail={detail} presentation={p} />
                ) : p.format === 'treemap' ? (
                  <RelationTreemap key={`${i}-${p.relation}-${p.sens}`} presentation={p} />
                ) : (
                  <RelationChevrons key={`${i}-${p.relation}-${p.sens}`} detail={detail} presentation={p} />
                ),
              )}
              <ObjectViews detail={detail} />
            </div>
            <div className="stack">{sheetBlock}</div>
            <div className="stack">{sideBlocks}</div>
          </div>
        ) : (
          <div className="carto-object-layout">
            <div className="stack">
              {identityBlock}
              {sheetBlock}
            </div>
            <div className="stack">
              {relationsBlock}
              {sideBlocks}
            </div>
          </div>
        )
      })()}
      {relating && detail ? (
        <RelateDialog
          spaceId={spaceId}
          branchId={branchId}
          catalog={catalog}
          source={relateSource(detail)}
          objects={objects}
          initialTarget={relateTarget}
          // Relation créée depuis la fiche : on y reste (Gael, 07/12/2026), la nouvelle
          // relation apparaît dans la liste ; sa fiche s'ouvre d'un clic sur la ligne.
          stayOnSource
          onClose={() => {
            setRelating(false)
            setRelateTarget(null)
          }}
        />
      ) : null}
    </>
  )
}

/** Le résumé d'un objet tiré de sa fiche, comme la liste des objets le donnerait : la cible
 * fraîchement créée, avant que la liste relue ne la contienne. */
function summaryOf(saved: CartoObjectDetail): CartoObjectSummary {
  return {
    key: saved.key,
    type: saved.type,
    ref: saved.ref,
    type_title: saved.type_title,
    archimate: saved.archimate,
    details: saved.details,
    name: saved.name,
    excerpt: '',
    properties: [],
    relations: 0,
    is_relation: false,
    source: null,
    target: null,
    path: saved.path,
    dates: null,
    state: 'created',
  }
}

function relateSource(detail: CartoObjectDetail): RelateSource {
  return { key: detail.key, ref: detail.ref, name: detail.name, type_title: detail.type_title, archimate: detail.archimate }
}

/** Fiche d'une relation : source → cible, reliées par le type et la valeur de son
 * attribut (« écriture → lecture » quand elle change). Figées : un clic sur un nom
 * ouvre la fiche de l'objet. */
function RelationBand({ catalog, detail, properties }: { catalog: CartoCatalog; detail: CartoObjectDetail; properties: Props }) {
  const { t } = useTranslation()
  // Une extrémité non visible reste nommée, sa fiche est refusée (ticket 11e4a372).
  const fiche = useFicheGuard()
  const info = catalog.types.find((ty) => ty.name === detail.archimate)
  const label = (values: Props) => {
    for (const a of info?.attributes ?? []) {
      const found = a.values.find((v) => v.value === values[a.name])?.label
      if (found) return found
    }
    return ''
  }
  const before = label(detail.properties)
  const now = label(properties)
  const value = before && now && before !== now ? `${before} → ${now}` : now || before
  const ends = detail.ends!
  return (
    <section className="panel carto-section" aria-label={t('cartoBandTitle')}>
      <div className="carto-band carto-relate-band">
        {(['source', 'target'] as const).map((end, index) => {
          const e = ends[end]
          const icon = catalog.types.find((ty) => ty.name === e.archimate)?.icon
          const card = (
            <div key={end} className="carto-end">
              <span className="carto-icon-tile carto-icon-tile-lg">{icon ? <ArchimateIcon svg={icon} className="archimate-icon-lg" /> : null}</span>
              <div className="carto-end-text">
                <span className="carto-filter-label">{t(`cartoEnd_${end}`)}</span>
                {e.exists && e.ref ? (
                  <Link to={cartoObjectPath(e.ref)} className="link-strong" onClick={fiche.guard({ viewable: e.viewable })}>
                    {e.name}
                  </Link>
                ) : (
                  <span className="text-danger">{e.key}</span>
                )}
                <span className="mono muted small">{e.key}</span>
              </div>
              <span className="mono muted small carto-end-type">
                {t('cartoEndType', {
                  type: e.is_relation ? t('cartoRelationOf', { type: e.type_title }) : e.type_title,
                })}
              </span>
            </div>
          )
          if (index === 0) {
            return [
              card,
              <div key="arrow" className="carto-arrow">
                <strong>{detail.type_title}</strong>
                {value ? <span className="carto-arrow-value">{value}</span> : null}
                <span className="carto-arrow-line" aria-hidden="true" />
              </div>,
            ]
          }
          return card
        })}
      </div>
      <p className="muted small">{t('cartoBandHint')}</p>
    </section>
  )
}

function RuleSection({ catalog, detail }: { catalog: CartoCatalog; detail: CartoObjectDetail }) {
  const { t } = useTranslation()
  const label = (name: string | null | undefined) => catalog.types.find((ty) => ty.name === name)?.label ?? name ?? '—'
  const ends = detail.ends!
  const source = ends.source.is_relation ? t('cartoARelation') : label(ends.source.archimate)
  const target = ends.target.is_relation ? t('cartoARelation') : label(ends.target.archimate)
  return (
    <section className="panel carto-section" aria-label={t('cartoRuleTitle')}>
      <h2 className="carto-detail-title">{t('cartoRuleTitle')}</h2>
      <p>{t('cartoRuleText', { source, target })}</p>
      <div className="carto-chips">
        {(detail.rule ?? []).map((name) => (
          <span key={name} className={name === detail.archimate ? 'carto-prop-chip' : 'pill'}>
            {label(name)}
          </span>
        ))}
      </div>
    </section>
  )
}

function PropertiesSection({
  spaceId,
  branchId,
  detailLinks,
  schema,
  computed,
  typeSlug,
  typeTitle,
  properties,
  saved,
  opened,
  readOnly,
  problems,
  missing,
  categories,
  settings,
  icons,
  base,
  conditions,
  history,
  categoriesPending,
  onErrors,
  onChange,
  onOpen,
}: {
  spaceId: string
  branchId: string
  categories: CartoCategories | null
  /** Les réglages d'affichage des propriétés du type (contrôle, ticket 3d47f578). */
  settings?: Record<string, Record<string, unknown>>
  /** Les icônes qu'emploient ses affichages par valeur (ticket 1341837e). */
  icons?: Record<string, { label: string; svg: string }>
  /** La clé, le nom et la documentation de l'objet, pour un gabarit de lien (04b3b489). */
  base?: Record<string, unknown>
  /** Les propriétés cachées par leur condition d'affichage (ticket b808461a). */
  conditions?: ConditionState | null
  /** L'objet enregistré : l'horloge de chaque ligne montre son historique (81d9e8be). */
  history?: HistorySource
  /** Les catégories du type ne sont pas encore lues : la fiche attend ses sections. */
  categoriesPending: boolean
  onErrors: (paths: Set<string>) => void
  detailLinks: CartoObjectReferentielLink[]
  schema: Props | null
  /** Les propriétés calculées (ticket 3846b80d) : verrouillées, marquées « calculé ». */
  computed?: Set<string>
  typeSlug: string
  typeTitle: string
  properties: Props
  saved: Props
  opened: string[]
  /** La propertyGrid en lecture : pas le droit d'écrire, ou fiche pas encore en édition. */
  readOnly: boolean
  problems: FieldProblems
  missing: string[]
  onChange: (next: Props) => void
  onOpen: (property: string) => void
}) {
  const { t } = useTranslation()
  const all = propertyNames(schema)
  // Les propriétés liées à un référentiel (ticket 43478978) se choisissent dans ses
  // valeurs, au-dessus des autres : elles sortent de la liste.
  const choices = useLinkChoices(spaceId, branchId, typeSlug).data
  const display = useCartoDisplay(spaceId, branchId, typeSlug).data
  const linked = linkedProperties(choices)
  const shown = schema && linked.size > 0 ? withoutProperties(schema, linked) : schema
  return (
    <section className="panel carto-section" aria-label={t('cartoPropertiesOf', { type: typeTitle })}>
      <div className="row carto-section-head">
        <h2 className="carto-detail-title">{t('cartoPropertiesOf', { type: typeTitle || '—' })}</h2>
        {/* Ticket dc564209 (reprise du 30/11) : « Modifier l'objet » passe la
            propertyGrid en édition ; le type se modifie dans sa propre fiche (la
            fenêtre par-dessus l'objet était un malentendu). */}
        <div className="row carto-section-actions">
          {/* La page du type ramène à cette fiche (bug b2a1ef3b). */}
          {typeSlug ? (
            <OriginLink to={`/cartographie/types/${encodeURIComponent(typeSlug)}`} className="link-strong small">
              {t('cartoEditType')}
            </OriginLink>
          ) : null}
        </div>
      </div>
      {!schema ? <p className="muted">{t('cartoChooseTypeFirst')}</p> : null}
      {schema && all.length === 0 ? <p className="muted">{t('cartoNoProperties')}</p> : null}
      {schema ? (
        <DisplayIcons icons={icons}>
        <ReferentielFields
          choices={choices}
          display={display}
          settings={settings}
          values={properties}
          saved={saved}
          detailLinks={detailLinks}
          readOnly={readOnly}
          onChange={onChange}
        />
        </DisplayIcons>
      ) : null}
      {shown && categoriesPending ? <p className="muted">{t('loading')}</p> : null}
      {shown && !categoriesPending ? (
        <FoldedProperties
          schema={shown}
          values={properties}
          saved={saved}
          opened={opened}
          readOnly={readOnly}
          problems={problems}
          categories={categories}
          settings={settings}
          icons={icons}
          base={base}
          conditions={conditions}
          history={history}
          remarkPath="proprietes"
          locked={computed ? [...computed] : undefined}
          marks={computed ? new Map([...computed].map((p) => [p, t('pgComputedBadge')])) : undefined}
          label={t('cartoPropertiesOf', { type: typeTitle || '—' })}
          onErrors={onErrors}
          onChange={onChange}
          onOpen={onOpen}
        />
      ) : null}
      {missing.length > 0 ? (
        <p className="field-error" role="alert">
          {t('cartoMissingRequired', { properties: missing.join(', ') })}
        </p>
      ) : null}
    </section>
  )
}

/** Le schéma où les propriétés calculées (ticket 3846b80d) sont en lecture seule et ne sont plus obligatoires à la saisie (le serveur les pose). */
function lockedSchema(schema: Props, names: Set<string>): Props {
  const props = (schema.properties ?? {}) as Record<string, Record<string, unknown>>
  const properties = Object.fromEntries(
    Object.entries(props).map(([name, s]) =>
      names.has(name)
        ? [name, { ...s, readOnly: true }]
        : [name, s],
    ),
  )
  const required = Array.isArray(schema.required) ? schema.required.filter((r) => !names.has(String(r))) : undefined
  return { ...schema, properties, ...(required ? { required } : {}) }
}

/** Le schéma sans ces propriétés (celles que porte un lien vers un référentiel). */
function withoutProperties(schema: Props, names: Set<string>): Props {
  const properties = Object.fromEntries(
    Object.entries((schema.properties ?? {}) as Record<string, unknown>).filter(([name]) => !names.has(name)),
  )
  const required = Array.isArray(schema.required) ? schema.required.filter((r) => !names.has(String(r))) : undefined
  return { ...schema, properties, ...(required ? { required } : {}) }
}

function relationLabel(r: CartoRelationSide, info: ArchimateTypeInfo | undefined, direction: 'out' | 'in'): string {
  // L'attribut renseigné de la relation (« écriture » pour un accès), sinon le verbe.
  for (const a of info?.attributes ?? []) {
    const value = r.properties[a.name]
    const label = a.values.find((v) => v.value === value)?.label
    if (label) return label
  }
  return info?.verbs?.[direction] ?? ''
}

// Ce qui peut séparer le nom de l'objet de la suite du nom d'une relation.
const NAME_SEPARATORS = '\\s\\-\u2013\u2014:·/|>,.;'

/** Le nom d'une relation sans le nom de l'objet affiché en tête (Gael, 14/12/2026, ticket
 *  4cf88d94 : sur sa propre fiche, le répéter n'apprend rien). Casse et espaces en trop
 *  ignorés ; il faut un séparateur après, sinon un mot plus long serait coupé. Le nom complet
 *  est gardé quand il ne resterait rien. */
export function withoutObjectName(name: string, objectName: string): string {
  const words = objectName.trim().split(/\s+/).filter(Boolean)
  if (words.length === 0) return name
  const head = words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+')
  const match = new RegExp(`^\\s*${head}[${NAME_SEPARATORS}]+`, 'iu').exec(name)
  const rest = match ? name.slice(match[0].length).trim() : ''
  return rest || name
}

export function RelationsSection({
  catalog,
  detail,
  onRelate,
  lockedHint = null,
  picked,
  onPick,
}: {
  catalog: CartoCatalog
  detail: CartoObjectDetail
  onRelate: (() => void) | null
  /** Objet verrouillé : « + Relier » reste visible, désactivé, avec la raison au survol. */
  lockedHint?: string | null
  picked: string | null
  onPick: (ref: string) => void
}) {
  const { t } = useTranslation()
  const { outgoing, incoming } = detail.relations
  const title = detail.ends ? t('cartoRelationsOnRelation') : t('cartoRelationsTitle')
  // Ticket 7f35a574 : un diagramme par type de relation présent sur la fiche.
  const relationTypes = relationTypesOf(outgoing, incoming)
  const [diagram, setDiagram] = useState<string | null>(null)
  const shownType = relationTypes.find((rt) => rt.type === diagram)
  const closeDiagram = useCallback(() => setDiagram(null), [])
  const arrowLabel = (r: CartoRelationSide, direction: 'out' | 'in') =>
    r.name && r.name !== r.key ? r.name : relationLabel(r, catalog.types.find((ty) => ty.name === r.archimate), direction)
  // Filtre texte et filtre par type de relation (ticket 14847b11, Gael : « un champ
  // filtre sur le panneau des relations, et filtrer par type de relation »). Aucun type
  // choisi : tous.
  const [filter, setFilter] = useState('')
  const [types, setTypes] = useState<Set<string>>(() => new Set())
  // Les objets liés cochés (Gael, 13/12/2026 : « quand la liste des liaisons est énorme… une
  // liste de sélection multiple, l'utilisateur coche ce qu'il veut afficher ») ; aucun : tous.
  const [others, setOthers] = useState<Set<string>>(() => new Set())
  const needle = asciiLower(filter.trim())
  const keep = (r: CartoRelationSide) =>
    (types.size === 0 || types.has(r.type)) &&
    (others.size === 0 || others.has(otherId(r))) &&
    (!needle ||
      asciiLower(`${r.name} ${r.key} ${r.type_title} ${r.other.name ?? ''} ${r.other.key ?? ''}`).includes(needle))
  const shownOut = outgoing.filter(keep)
  const shownIn = incoming.filter(keep)
  // Sortantes et entrantes dans deux onglets (Gael, 13/12/2026 : « ça permet de regrouper et
  // de remonter les blocs ») ; sans relation sortante, l'onglet des entrantes d'abord.
  const [tab, setTab] = useState<'out' | 'in'>(outgoing.length === 0 && incoming.length > 0 ? 'in' : 'out')
  const tabRows = tab === 'out' ? shownOut : shownIn
  const objectItems = checkItemsOf([...outgoing, ...incoming], otherId, (r) => ({
    name: r.other.name ?? r.other.key ?? otherId(r),
    key: r.other.key ?? '',
  }))
  const typeItems = checkItemsOf([...outgoing, ...incoming], (r) => r.type, (r) => ({ name: r.type_title, key: '' }))
  return (
    <section className="panel carto-section" aria-label={title}>
      <div className="row carto-section-head">
        <h2 className="carto-detail-title">
          {title} · {outgoing.length + incoming.length}
        </h2>
        {onRelate ? (
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={lockedHint !== null}
            title={lockedHint ?? undefined}
            onClick={onRelate}
          >
            {t('cartoRelate')}
          </button>
        ) : null}
      </div>
      <p className="muted small">{detail.ends ? t('cartoRelationsOnRelationHint') : t('cartoRelationsHint')}</p>
      {relationTypes.length > 0 ? (
        <div className="row carto-rel-diagrams">
          {relationTypes.map((rt) => (
            <button key={rt.type} type="button" className="btn btn-sm" onClick={() => setDiagram(rt.type)}>
              {t('cartoRelDiagramButton', { relation: rt.title, count: rt.outgoing.length + rt.incoming.length })}
            </button>
          ))}
          {/* Deux filtres à cocher (Gael, 13/12/2026) : les objets liés, les types de relation.
              Les types remplacent les pastilles, qui n'apparaissaient qu'à partir de deux types. */}
          <CheckMenu items={objectItems} picked={others} onChange={setOthers} texts={OBJECT_MENU} />
          <CheckMenu items={typeItems} picked={types} onChange={setTypes} texts={TYPE_MENU} />
        </div>
      ) : null}
      {shownType ? (
        <RelationTypeDiagram
          center={{ name: detail.name, key: detail.key, ref: detail.ref, typeTitle: detail.type_title, documentation: detail.documentation ?? '' }}
          typeTitle={shownType.title}
          outgoing={shownType.outgoing}
          incoming={shownType.incoming}
          labelOf={arrowLabel}
          onClose={closeDiagram}
        />
      ) : null}
      {outgoing.length + incoming.length === 0 ? <p className="muted">{t('cartoRelationsNone')}</p> : null}
      {outgoing.length + incoming.length > 0 ? (
        <div className="stack carto-relations-filters">
          <input
            type="search"
            className="input"
            aria-label={t('cartoRelationsFilter')}
            placeholder={t('cartoRelationsFilter')}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </div>
      ) : null}
      {outgoing.length + incoming.length > 0 && shownOut.length + shownIn.length === 0 ? (
        <p className="muted">{t('cartoRelationsFilterNone')}</p>
      ) : null}
      {outgoing.length + incoming.length > 0 ? (
        <div className="tabs" role="tablist" aria-label={t('cartoRelationsDirection')}>
          {(['out', 'in'] as const).map((direction) => (
            <button
              key={direction}
              type="button"
              role="tab"
              aria-selected={tab === direction}
              className={`tab${tab === direction ? ' active' : ''}`}
              onClick={() => setTab(direction)}
            >
              {t(`cartoRelations_${direction}`)} · {(direction === 'out' ? shownOut : shownIn).length}
            </button>
          ))}
        </div>
      ) : null}
      {tabRows.length > 0 ? (
        <div key={tab} className="stack carto-relations" role="tabpanel">
          {/* Une ligne par type de relation et objet lié (Gael, 13/12/2026 : « regrouper
              visuellement les objets par type de relation »), huit lignes visibles, le reste
              par la barre de défilement. */}
          <div className="stack carto-relation-groups">
            {groupRelations(tabRows).map((group) => (
              <RelationGroup
                key={group.id}
                relations={group.relations}
                direction={tab}
                info={catalog.types.find((ty) => ty.name === group.relations[0]!.archimate)}
                from={{ ref: detail.ref, name: detail.name }}
                picked={picked}
                onPick={onPick}
              />
            ))}
          </div>
        </div>
      ) : shownOut.length + shownIn.length > 0 ? (
        <p className="muted">{t(`cartoRelationsNoneSide_${tab}`)}</p>
      ) : null}
    </section>
  )
}

/** L'objet lié d'une relation, tel qu'on le coche et qu'on le regroupe. */
function otherId(r: CartoRelationSide): string {
  return r.other.ref ?? r.other.key ?? ''
}

/** Les relations par type et objet lié, dans l'ordre de leur première apparition. */
export function groupRelations(rows: CartoRelationSide[]): { id: string; relations: CartoRelationSide[] }[] {
  const groups = new Map<string, CartoRelationSide[]>()
  for (const r of rows) {
    const id = `${r.type}|${otherId(r)}`
    const list = groups.get(id)
    if (list) list.push(r)
    else groups.set(id, [r])
  }
  return [...groups].map(([id, relations]) => ({ id, relations }))
}

/** Une entrée d'un menu à cocher : ce qu'on coche, son nom, sa clé, son nombre de relations. */
interface CheckItem {
  id: string
  name: string
  key: string
  count: number
}

/** Les entrées d'un menu à cocher tirées des relations, comptées, triées par nom. */
function checkItemsOf(
  relations: CartoRelationSide[],
  idOf: (r: CartoRelationSide) => string,
  describe: (r: CartoRelationSide) => { name: string; key: string },
): CheckItem[] {
  const items = new Map<string, CheckItem>()
  for (const r of relations) {
    const id = idOf(r)
    const known = items.get(id)
    if (known) known.count += 1
    else items.set(id, { id, ...describe(r), count: 1 })
  }
  return [...items.values()].sort((a, b) => a.name.localeCompare(b.name))
}

/** Les textes d'un menu à cocher (clés de traduction). */
interface CheckMenuTexts {
  title: string
  all: string
  picked: string
  filter: string
}

const OBJECT_MENU: CheckMenuTexts = {
  title: 'cartoRelObjects',
  all: 'cartoRelObjectsAll',
  picked: 'cartoRelObjectsPicked',
  filter: 'cartoRelObjectsFilter',
}
const TYPE_MENU: CheckMenuTexts = {
  title: 'cartoRelTypes',
  all: 'cartoRelTypesAll',
  picked: 'cartoRelTypesPicked',
  filter: 'cartoRelTypesFilter',
}

/** Un filtre à cocher du panneau des relations (objets liés, types de relation) : une liste
 *  filtrable, une fiche pouvant en avoir des dizaines. Rien de coché : toutes les relations. */
function CheckMenu({
  items,
  picked,
  onChange,
  texts,
}: {
  items: CheckItem[]
  picked: Set<string>
  onChange: (picked: Set<string>) => void
  texts: CheckMenuTexts
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', escape)
    }
  }, [open])
  const needle = asciiLower(filter.trim())
  const listed = items.filter((o) => !needle || asciiLower(`${o.name} ${o.key}`).includes(needle))
  const toggle = (id: string, on: boolean) => {
    const next = new Set(picked)
    if (on) next.add(id)
    else next.delete(id)
    onChange(next)
  }
  return (
    <div className="menu-anchor" ref={box}>
      <button type="button" className="btn btn-sm" aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((v) => !v)}>
        {picked.size > 0 ? t(texts.picked, { count: picked.size }) : t(texts.all)}
      </button>
      {open ? (
        <div className="menu-popover menu-popover-left stack stack-tight carto-rel-objects" role="group" aria-label={t(texts.title)}>
          <input
            type="search"
            className="input"
            autoFocus
            aria-label={t(texts.filter)}
            placeholder={t(texts.filter)}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          {picked.size > 0 ? (
            <button type="button" className="link-button small" onClick={() => onChange(new Set())}>
              {t('cartoRelObjectsClear')}
            </button>
          ) : null}
          <div className="carto-rel-objects-list">
            {listed.map((o) => (
              <label key={o.id} className="row small">
                <input type="checkbox" checked={picked.has(o.id)} onChange={(e) => toggle(o.id, e.target.checked)} />
                <span>{o.name}</span>
                {o.key ? <span className="mono muted">{o.key}</span> : null}
                <span className="muted">· {o.count}</span>
              </label>
            ))}
            {listed.length === 0 ? <p className="muted small">{t('cartoRelObjectsNone')}</p> : null}
          </div>
        </div>
      ) : null}
    </div>
  )
}

/** Les relations d'un même type vers un même objet : une ligne ; un clic la déplie et
 *  montre chaque relation (Gael, 13/12/2026). */
function RelationGroup({
  relations,
  direction,
  info,
  from,
  picked,
  onPick,
}: {
  relations: CartoRelationSide[]
  direction: 'out' | 'in'
  info: ArchimateTypeInfo | undefined
  from: { ref: string; name: string }
  picked: string | null
  onPick: (ref: string) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const first = relations[0]!
  const otherName = first.other.name ?? first.other.key ?? ''
  const toggle = () => setOpen((v) => !v)
  return (
    <div className="carto-relation-item">
      <div
        className={`carto-relation-row carto-relation-group${open ? ' open' : ''}`}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        aria-label={t('cartoRelGroup', { type: first.type_title, name: otherName, count: relations.length })}
        onClick={toggle}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            toggle()
          }
        }}
      >
        <div>
          <strong>{first.type_title}</strong>
          <div className="muted small">{relationLabel(first, info, direction)}</div>
        </div>
        {/* Plus de clé sous l'objet lié (Gael, 14/12/2026, ticket 4cf88d94). Un objet lié
            introuvable n'a pas d'autre nom que sa clé : elle reste alors son nom. */}
        <div>
          <strong className={first.other.exists ? '' : 'muted'}>{first.other.exists ? first.other.name : first.other.key}</strong>
        </div>
        <span className="badge badge-muted" aria-hidden="true">
          {relations.length}
        </span>
        <span className="carto-relation-caret" aria-hidden="true">
          {open ? '▾' : '▸'}
        </span>
      </div>
      {open ? (
        <div className="stack carto-relation-elements">
          {relations.map((r) => (
            <RelationElement
              key={r.ref}
              relation={r}
              fallback={relationLabel(r, info, direction) || r.type_title}
              from={from}
              picked={picked === r.ref}
              onPick={() => onPick(r.ref)}
            />
          ))}
        </div>
      ) : null}
    </div>
  )
}

/** Une relation d'un groupe déplié. Toute la ligne ouvre sa fiche, au clic comme avec
 *  Entrée (Gael, 14/12/2026, ticket 4cf88d94 : « rends toute la ligne sélectionnable ») ; sa
 *  description passe au survol, la ligne ne se déplie plus. Le nom complet n'y est repris que
 *  si la ligne le raccourcit : sinon l'infobulle répétait le libellé au-dessus de la
 *  description (Gael, 15/12/2026). La règle de la relation (ticket 12892431) garde un bouton à
 *  elle, puisque le nom n'en est plus un. */
function RelationElement({
  relation,
  fallback,
  from,
  picked,
  onPick,
}: {
  relation: CartoRelationSide
  /** Le libellé d'une relation sans nom : son verbe ou son type, jamais sa clé. */
  fallback: string
  from: { ref: string; name: string }
  picked: boolean
  onPick: () => void
}) {
  const navigate = useNavigate()
  const origin = useOrigin()
  const { t } = useTranslation()
  const named = relation.name && relation.name !== relation.key ? relation.name : ''
  const fullName = named || fallback
  const label = named ? withoutObjectName(named, from.name) : fallback
  const documentation = relation.documentation?.trim() ?? ''
  // La fiche de la relation garde d'où l'on vient : son retour y ramène.
  const open = () => navigate(withOrigin(cartoObjectPath(relation.ref), origin?.to), { state: { from } })
  const tip = useHoverTip<HTMLDivElement>()
  return (
    <div className="carto-relation-element-item">
      <div
        ref={tip.anchor}
        className={`carto-relation-element${picked ? ' selected' : ''}`}
        role="button"
        tabIndex={0}
        aria-label={t('cartoRelOpen', { name: fullName })}
        aria-describedby={tip.id}
        onClick={open}
        onKeyDown={(e) => {
          if (e.key === 'Escape') tip.dismiss()
          if (e.key === 'Enter') {
            e.preventDefault()
            open()
          }
        }}
        {...tip.handlers}
      >
        <strong className="carto-relation-element-name">{label}</strong>
        <IconButton
          icon="wand"
          className="btn-sm"
          label={t('cartoRelRuleOpen', { name: fullName })}
          onClick={(e) => {
            e.stopPropagation()
            onPick()
          }}
          onKeyDown={(e) => e.stopPropagation()}
        />
        <span className="carto-relation-caret" aria-hidden="true">
          ›
        </span>
      </div>
      {createPortal(
        <span id={tip.id} role="tooltip" className="pg-help-tip carto-rel-tip" hidden={!tip.open} style={tip.style}>
          {fullName !== label ? <strong>{fullName}</strong> : null}
          <span className={documentation ? 'carto-rel-tip-doc' : 'muted'}>{documentation || t('cartoRelDocNone')}</span>
        </span>,
        document.body,
      )}
    </div>
  )
}

const TIP_WIDTH = 360
const TIP_MARGIN = 8

/** Une infobulle posée sous son élément, au-dessus de la page : la liste des relations défile
 *  et couperait une infobulle placée dedans. Survol ou focus clavier l'ouvrent, Échap la
 *  referme (comme l'aide d'une propriété, HelpIcon). */
function useHoverTip<E extends HTMLElement>() {
  const id = useId()
  const anchor = useRef<E>(null)
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const [style, setStyle] = useState<CSSProperties>({})
  const open = (hovered || focused) && !dismissed
  useLayoutEffect(() => {
    if (!open || !anchor.current) return
    const rect = anchor.current.getBoundingClientRect()
    const left = Math.max(TIP_MARGIN, Math.min(rect.left, window.innerWidth - TIP_WIDTH - TIP_MARGIN))
    setStyle({ top: rect.bottom + 4, left, maxWidth: TIP_WIDTH })
  }, [open])
  const show = (set: (v: boolean) => void) => () => {
    setDismissed(false)
    set(true)
  }
  return {
    id,
    anchor,
    open,
    style,
    dismiss: () => setDismissed(true),
    handlers: {
      onMouseEnter: show(setHovered),
      onMouseLeave: () => setHovered(false),
      onFocus: show(setFocused),
      onBlur: () => setFocused(false),
    },
  }
}

type DetailSectionProps = {
  spaceId: string
  branchId: string
  detail: CartoObjectDetail
  objects: CartoObjectSummary[]
  readOnly: boolean
}

/** « Détail séquence » d'un objet `x-details: sequence` (ticket 53812186) : ses séquences,
 *  autant qu'il en faut (Gael, 02/12/2026), créer ou rattacher. */
function SequenceDetailSection({ spaceId, branchId, detail, objects, readOnly }: DetailSectionProps) {
  const { t } = useTranslation()
  const kind: DetailKind = {
    title: t('cartoSequenceDetail'),
    none: t('cartoSequenceDetailNone'),
    queryKey: 'carto-sequences',
    scope: [spaceId, branchId],
    list: async () => (await api.listCartoSequences(spaceId, branchId)).sequences ?? [],
    attach: (key, ref) => api.attachCartoSequence(spaceId, branchId, key, ref),
    pathOf: cartoSequencePath,
    invalidated: SEQUENCE_INVALIDATED,
    renderNew: (taken, onClose) => (
      <NewSequenceDialog spaceId={spaceId} branchId={branchId} choices={detailChoices(objects, 'sequence')} taken={taken} initialDetail={detail.ref} onClose={onClose} />
    ),
  }
  return (
    <DetailDocumentsSection
      kind={kind}
      objectRef={detail.ref}
      attached={detail.sequences ?? []}
      descriptions={detail.detail_descriptions?.sequences}
      readOnly={readOnly}
    />
  )
}

/** « Détail DMN » d'un objet `x-details: dmn` (tickets 2b16e67b et c5a78542). */
function DmnDetailSection({ spaceId, branchId, detail, objects, readOnly }: DetailSectionProps) {
  const { t } = useTranslation()
  const kind: DetailKind = {
    title: t('cartoDmnDetail'),
    none: t('cartoNoDmnDetail'),
    queryKey: 'carto-decisions',
    scope: [spaceId, branchId],
    list: async () => (await api.listCartoDecisions(spaceId, branchId)).decisions ?? [],
    attach: (key, ref) => api.attachCartoDecision(spaceId, branchId, key, ref),
    pathOf: cartoDecisionPath,
    invalidated: ['carto-decision', 'carto-object', 'draft', 'draftChanges'],
    renderNew: (taken, onClose) => (
      <NewDecisionDialog spaceId={spaceId} branchId={branchId} choices={detailChoices(objects, 'dmn')} taken={taken} initialDetail={detail.ref} onClose={onClose} />
    ),
  }
  return (
    <DetailDocumentsSection
      kind={kind}
      objectRef={detail.ref}
      attached={detail.decisions ?? []}
      descriptions={detail.detail_descriptions?.decisions}
      readOnly={readOnly}
    />
  )
}

/** « Détail BPMN » d'un processus métier (ticket 7e061c3e) : ses processus BPMN, autant
 *  qu'il en faut (Gael, 02/12/2026), créer ou rattacher. */
function BpmnDetailSection({ spaceId, branchId, detail, objects, readOnly }: DetailSectionProps) {
  const { t } = useTranslation()
  const kind: DetailKind = {
    title: t('cartoBpmnDetail'),
    none: t('cartoNoBpmnDetail'),
    queryKey: 'carto-processes',
    scope: [spaceId, branchId],
    list: async () => (await api.listCartoProcesses(spaceId, branchId)).processes ?? [],
    attach: (key, ref) => api.attachCartoProcess(spaceId, branchId, key, ref),
    pathOf: cartoProcessPath,
    invalidated: ['carto-process', 'carto-object', 'draft', 'draftChanges'],
    renderNew: (taken, onClose) => (
      <NewProcessDialog spaceId={spaceId} branchId={branchId} choices={detailChoices(objects, 'bpmn')} taken={taken} initialDetail={detail.ref} onClose={onClose} />
    ),
  }
  return (
    <DetailDocumentsSection
      kind={kind}
      objectRef={detail.ref}
      attached={detail.processes ?? []}
      descriptions={detail.detail_descriptions?.processes}
      readOnly={readOnly}
    />
  )
}

/** Les documents qui citent l'objet, chacun avec un lien qui l'ouvre : les modèles qui le
 *  retiennent, les séquences dont le diagramme le cite (ticket d5c307a2). */
function CitingSection({
  title,
  documents,
  children,
}: {
  title: string
  documents: { id: string; name: string; to: string; description?: string }[]
  children?: ReactNode
}) {
  return (
    <section className="panel carto-section" aria-label={title}>
      <h2 className="carto-detail-title">{title}</h2>
      <ul className="carto-model-uses">
        {documents.map((d) => (
          <li key={d.id}>
            <Link to={d.to}>{d.name}</Link>
            <DocumentDescription text={d.description} />
          </li>
        ))}
      </ul>
      {children}
    </section>
  )
}

/** Les modèles qui retiennent l'objet : il ne se supprime pas tant qu'ils le retiennent. */
function ModelsSection({ models, objectKey }: { models: CartoObjectDetail['models']; objectKey: string }) {
  const { t } = useTranslation()
  return (
    <CitingSection
      title={t('cartoObjectModels')}
      documents={models.map((m) => ({ id: m.slug, name: m.name, to: cartoModelPath(m.slug, objectKey), description: m.description }))}
    >
      <p className="carto-in-use" role="note">
        {t('cartoDeleteRefusedModel', { count: models.length, models: models.map((m) => m.name).join(', ') })}
      </p>
    </CitingSection>
  )
}

/** Les séquences dont le diagramme cite l'objet parmi ses objets liés (`diagram.references`,
 *  ticket d5c307a2) ou par la `reference` d'un participant ou d'un message (ticket 481c0dc1),
 *  distinctes de celles qui le détaillent ; leur suppression reste permise. */
function SequencesCitingSection({ sequences }: { sequences: NonNullable<CartoObjectDetail['sequences_citing']> }) {
  const { t } = useTranslation()
  return (
    <CitingSection
      title={t('cartoObjectSequencesCiting')}
      documents={sequences.map((s) => ({ id: s.key, name: s.name, to: cartoSequencePath(s.key), description: s.description }))}
    />
  )
}

function FileSection({ detail, typeSlug, keyValue }: { detail: CartoObjectDetail | null; typeSlug: string; keyValue: string }) {
  const { t, i18n } = useTranslation()
  const path = detail?.path ?? (typeSlug && keyValue ? `cartographie/objets/${typeSlug}/${keyValue.toLowerCase()}.yaml` : '—')
  const dates = detail?.dates
  return (
    <section className="panel carto-section" aria-label={t('cartoFile')}>
      <h2 className="carto-detail-title">{t('cartoFile')}</h2>
      <dl className="carto-file-list">
        <dt>{t('cartoFile')}</dt>
        <dd className="mono">{path}</dd>
        {dates ? (
          <>
            <dt>{t('cartoCreated')}</dt>
            <dd>{t('cartoDateBy', { date: longDate(dates.created_at, i18n.resolvedLanguage), author: dates.created_by })}</dd>
            <dt>{t('cartoModified')}</dt>
            <dd>{t('cartoDateBy', { date: longDate(dates.updated_at, i18n.resolvedLanguage), author: dates.updated_by })}</dd>
          </>
        ) : (
          <>
            <dt>{t('cartoCreated')}</dt>
            <dd className="muted">{t('cartoNotPublished')}</dd>
          </>
        )}
      </dl>
      <p className="info-note small">{t('cartoFileNote')}</p>
    </section>
  )
}

function DeleteObject({
  used,
  busy,
  lockedHint,
  onDelete,
}: {
  used: number
  busy: boolean
  lockedHint: string | null
  onDelete: () => void
}) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  if (confirming) {
    return (
      <>
        <BusyButton type="button" className="btn btn-danger" busy={busy} busyText={t('cartoDeleteBusy')} onClick={onDelete}>
          {t('cartoDeleteObjectYes')}
        </BusyButton>
        <button type="button" className="btn" onClick={() => setConfirming(false)}>
          {t('cancelEdit')}
        </button>
      </>
    )
  }
  return (
    <button
      type="button"
      className="btn"
      disabled={used > 0 || lockedHint !== null}
      title={lockedHint ?? undefined}
      onClick={() => setConfirming(true)}
    >
      {t('cartoDeleteObject')}
    </button>
  )
}

/** Les propriétés d'un objet qu'une remarque peut viser, par leur chemin dans son fichier
 * (`nom`, `documentation`, `proprietes.<clé>`) et leur titre dans le schéma du type. */
export function remarkProperties(
  schema: Record<string, unknown> | null,
  nameLabel: string,
  documentationLabel: string,
): RemarkProperty[] {
  const props = (schema?.properties ?? {}) as Record<string, { title?: unknown }>
  return [
    { path: 'nom', label: nameLabel },
    { path: 'documentation', label: documentationLabel },
    ...Object.entries(props).map(([key, def]) => ({
      path: `proprietes.${key}`,
      label: typeof def?.title === 'string' && def.title ? def.title : key,
    })),
  ]
}
