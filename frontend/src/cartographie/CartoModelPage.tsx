import { useCallback, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { fileProblemLine } from './problemLine'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { BackLink, useOrigin } from '../navigation/origin'
import { api } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { DIAGRAM_ARCHIMATE, UPDATE, diagramKind, useKindRights } from '../kindRights'
import { DomainChip, useCanPlace, useDomainBackPath } from './PlaceInDomain'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { ModelDiagram } from './ModelDiagram'
import { ModelInspector } from './ModelInspector'
import type { DiagramSelection, GenericSelection, ObjectEdit, ObjectRefusal } from './ModelInspector'
import { AttachDialog } from './AttachDialog'
import type { CartoAttachAdmitted, CartoDropResult } from '../apiClient'
import { SplitPane } from '../components/SplitPane'
import { MODELS_TAB_PATH, MODEL_FOCUS_PARAM, cartoModelPath } from './ModelsTab'
import type {
  ArchimateDelegates,
  ArchimateElement,
  ArchimateGeneric,
  ArchimateLegendItem,
  ArchimateNewView,
  ConnectResult,
} from './urbanArchimate'
import { ConnectDialog } from './ConnectDialog'
import { WikiHelp, wikiUrl } from '../components/WikiHelp'
import { Icon, IconButton } from '../components/IconButton'
import { ShortcutsDialog } from '../components/ShortcutsDialog'
import { SHORTCUTS, modText, useShortcutText, useShortcuts, withShortcut } from '../components/shortcuts'
import { STRETCHED_CLASS, SaveIconButton, StretchButton, useWorkStretch } from './workStretch'
import type { ExposeControls } from '../snapshots/ExposeButton'
import { VanishedBanner, forEditor, isMoved, vanishedOf, vanishedOfError } from './VanishedItems'
import { DiagramExportDialog } from './DiagramExport'
import { ModelPropertiesDialog } from './ModelPropertiesDialog'
import { DiagramTagsSection } from './DiagramTagsSection'
import { AddViewDialog } from './AddViewDialog'
import type { ModelIdentity } from './ModelPropertiesDialog'
import { ExposeButton } from '../snapshots/ExposeButton'
import { cartoModelHydratedQuery } from './diagramQueries'
import { useEditorContent } from './editorContent'
import { ChangedElsewhereNotice } from './ChangedElsewhereNotice'
import { useRelatedNames } from './relatedNames'
import { relationStylesOf } from './relationStyles'
import type { CultureControls } from './ModelCultures'
import type { LegendControls } from './ModelLegend'
import type { NoteColorControls } from './NoteColor'
import { ManagedCulturesProvider, managedOrNull, useManagedCultures } from '../definitions/managedCultures'
import { ReferencingColumnsSection } from '../contrats/ReferencingColumns'

// Page d'un modèle de la cartographie (on y arrive par « Ouvrir », ticket 5a05c7bb) :
// le diagramme occupe la page (ticket f5421cc7). Ossie lit le modèle et le passe
// hydraté au composant urban-archimate ; la boîte à outils (objets et relations
// existants de l'espace), la pose et les relations permises lui viennent d'Ossie,
// qui reste la seule source. Sans le droit « Cartographie : modifier » : lecture seule.
// « Enregistrer » (ticket c3dd045c) écrit ce que rend le composant (modèle, graphique,
// nouvelles relations) en un seul enregistrement du brouillon, puis recharge le modèle.
// Ticket 5468fbed : à droite du diagramme, l'inspecteur de l'élément sélectionné ; les
// objets qu'on y modifie partent avec le modèle, dans le même enregistrement.
// urban-archimate 0.2.0 : la boîte à outils ne propose que les relations entre les
// objets posés sur la vue courante, moins celles déjà posées (ticket da6d73de) ; relier deux
// objets ouvre la fenêtre « Relier » d'Ossie, qui propose de reprendre des relations
// existantes ou d'en créer une (délégué `connect`, ticket b7e31e48).

/** Le groupe des relations existantes de la boîte à outils (son libellé est traduit ici). */
const RELATIONS_GROUP = 'relations'
const EDITOR_ID = 'carto-model'

// Les objets de la dernière copie, clé → `type/CLÉ` (ticket 5c7290d2). Le composant garde sa
// copie à l'échelle de la page : elle survit au changement de vue et de modèle. Ossie retient
// donc, à la copie, le type de chaque clé du modèle copié, pour que le collage dans un autre
// modèle désigne les mêmes objets (une clé seule peut être portée par plusieurs types).
const copiedRefs = new Map<string, string>()

export function CartoModelPage() {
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
      <ModelScreen key={slug} spaceId={ws.spaceId} branchId={ws.branchId} slug={slug} />
    </UnsavedProvider>
  )
}

function ModelScreen({ spaceId, branchId, slug }: { spaceId: string; branchId: string; slug: string }) {
  const { t } = useTranslation()
  // La recherche du diagramme trouve aussi un objet par le nom d'un objet relié.
  const related = useRelatedNames(spaceId, branchId)
  // « Modifier » sur Modèle ArchiMate (ticket 6aee9bd6) ; sans réglage, `cartographie:write`.
  const canWrite = useKindRights(spaceId)(diagramKind(DIAGRAM_ARCHIMATE), UPDATE)
  // Ranger dans un domaine (ticket 6de133fd) : en plus, `cartographie:write`, comme au serveur.
  const canPlace = useCanPlace(spaceId, DIAGRAM_ARCHIMATE)
  const modelsBack = useDomainBackPath(spaceId, branchId, { type: 'carto_modele', id: slug }, MODELS_TAB_PATH)
  const queryClient = useQueryClient()
  const element = useRef<ArchimateElement | null>(null)
  const [dirty, setDirty] = useState(false)
  const [exporting, setExporting] = useState(false)
  // Nom et description changés dans « Propriétés » (Gael, 12/12/2026), pas encore enregistrés :
  // ils partent avec le dessin au prochain « Enregistrer » (null : rien en attente).
  const [identity, setIdentity] = useState<ModelIdentity | null>(null)
  const [editingProperties, setEditingProperties] = useState(false)
  // Plein écran de travail (ticket fe227f74) : le dessin prend toute la fenêtre. Propre à la
  // visite de la page : rien n'est retenu d'une visite à l'autre. Le dessin se recalcule à
  // l'entrée et à la sortie (`workStretch.tsx`).
  const { stretched, toggle: toggleStretch } = useWorkStretch(() => {
    const canvas = element.current?.editor?.getDiagram().get('canvas') as { resized?: () => void } | undefined
    canvas?.resized?.()
  })
  const [showKeys, setShowKeys] = useState(false)
  const exposeControls = useRef<ExposeControls | null>(null)
  const navigate = useNavigate()
  const origin = useOrigin()
  // Les cultures du modèle et la culture affichée, telles que le composant les annonce
  // (`culture-change`, ticket cde9907e) : il les porte, l'écran ne fait que les montrer.
  const [cultureView, setCultureView] = useState<{ codes: string[]; shown: string | null }>({ codes: [], shown: null })
  // Un libellé posé : la grille relit ceux de l'objet dans le composant.
  const [, setLabelsRead] = useState(0)
  // La légende du modèle et le cartouche de la vue affichée, tels que le composant les annonce
  // (`legend-change`, ticket 87a8eec1) : il les porte, l'écran ne fait que les montrer.
  const [legendView, setLegendView] = useState<{ items: ArchimateLegendItem[]; shown: boolean }>({ items: [], shown: false })
  // Les cultures que « Propriétés » propose : les cultures gérées (Réglages), sinon toutes.
  const managedCultures = useManagedCultures(spaceId, branchId)
  const [selection, setSelection] = useState<DiagramSelection | null>(null)
  // Un générique sélectionné se relit dans le dessin à chaque modification (son nom change
  // sur le dessin, ticket 4a43e2d2) : ce compteur fait redessiner sa fiche.
  const [, setDrawn] = useState(0)
  // Les objets modifiés dans l'inspecteur (par `type/CLÉ`) et ceux dont la saisie est
  // invalide : ils attendent « Enregistrer ».
  const [edits, setEdits] = useState<Map<string, ObjectEdit>>(() => new Map())
  const [invalid, setInvalid] = useState<Set<string>>(() => new Set())
  // Le nombre d'éléments et de relations montré quand rien n'est sélectionné.
  const [counts, setCounts] = useState<{ elements: number; relationships: number } | null>(null)
  // Le geste « relier » en cours : la fenêtre « Relier » rend sa réponse au composant.
  const [connecting, setConnecting] = useState<{
    source: string
    target: string
    resolve: (result: ConnectResult | null) => void
  } | null>(null)
  // Ticket 51f4a51c : les clés provisoires des nouvelles relations d'un type à règle
  // d'identifiant active (clé → type), données au composant faute de mieux ; le serveur les
  // remplace à l'enregistrement par la clé de la règle. Gardées jusqu'à un enregistrement
  // réussi : un refus laisse le dessin tel quel, prêt à être renvoyé.
  const provisional = useRef<Map<string, string>>(new Map())
  // Le « + » des onglets en cours : la fenêtre « Nouvelle vue » rend sa réponse au composant.
  const [addingView, setAddingView] = useState<{ resolve: (view: ArchimateNewView | null) => void } | null>(null)
  // « Rattacher à un objet » d'un élément générique en cours (ticket 4a43e2d2) : la fenêtre
  // des processus (`AttachDialog`) rend l'objet choisi, ou rien.
  const [picking, setPicking] = useState<{
    generique: ArchimateGeneric
    choices: AttachChoice[]
    admitted: CartoAttachAdmitted
    resolve: (chosen: AttachChoice | null) => void
  } | null>(null)
  // Le titre des types de l'espace, pour la fiche d'un élément générique.
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  // Le style du trait des relations par type (ticket 1b3f33e3), tiré de la même liste : un
  // style changé sur la fiche d'un type l'invalide, le modèle rouvert le prend sans autre geste.
  const relationStyles = useMemo(() => relationStylesOf(types.data?.types), [types.data])
  // La liste des points de vue : celle de « Nouveau modèle » (même requête, même cache).
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  // La vue courante, que donne le contexte de la boîte à outils.
  const currentView = useRef<string | undefined>(undefined)
  // La vue affichée quand le dessin est vraiment recréé (passage en lecture seule) : rouverte
  // sur l'élément suivant, qui s'ouvre sinon sur la première vue (Gael, 10/12/2026 : « il faut
  // que ça reste sur la vue en cours »). Un modèle relu (après « Enregistrer », relecture du
  // compagnon) est rechargé dans le même élément sur la vue affichée (`ModelDiagram`) : rien à
  // retenir. La retenir aussi à l'enregistrement renvoyait le dessin sur une vue périmée
  // quand un rechargement venait plus tard.
  const viewToRestore = useRef<string | undefined>(undefined)
  // L'objet à montrer à l'ouverture (`?objet=CLÉ`, lien « Références » de sa fiche) : montré
  // au premier chargement seulement, pas à la relecture qui suit « Enregistrer ».
  const [searchParams] = useSearchParams()
  const focusOnOpen = useRef<string | null>(searchParams.get(MODEL_FOCUS_PARAM))
  // Retenu par le modèle sans être placé dans aucune vue : rien à montrer sur le dessin, on
  // le dit plutôt que d'ouvrir le modèle sans explication.
  const [notPlaced, setNotPlaced] = useState<string | null>(null)
  const displayedView = () => element.current?.editor?.currentVue?.id ?? currentView.current
  // Une relation posée (outil ou fenêtre « Relier ») ne change pas les éléments du modèle :
  // le composant ne redemande pas la boîte, Ossie le fait à la modification qui suit.
  const refreshOnChange = useRef(false)
  const onEdit = useCallback((ref: string, edit: ObjectEdit | null) => {
    setEdits((current) => {
      const next = new Map(current)
      if (edit) next.set(ref, edit)
      else next.delete(ref)
      return next
    })
  }, [])
  const onInvalid = useCallback((ref: string, bad: boolean) => {
    setInvalid((current) => {
      if (current.has(ref) === bad) return current
      const next = new Set(current)
      if (bad) next.add(ref)
      else next.delete(ref)
      return next
    })
  }, [])
  const model = useQuery({
    queryKey: ['carto-model', spaceId, branchId, slug],
    queryFn: () => api.getCartoModel(spaceId, branchId, slug),
  })
  useOpenedDocument(
    spaceId,
    model.data ? { documentType: 'carto_modele', name: model.data.name || slug, url: cartoModelPath(slug) } : null,
  )
  // Le composant garde le dessin en cours : on ne le recharge pas dans son dos (lecture
  // partagée avec le volet de la Documentation, ticket 47ee3580).
  const hydratedQuery = cartoModelHydratedQuery(spaceId, branchId, slug)
  const hydratedKey = hydratedQuery.queryKey
  // De « Enregistrer » au chargement du modèle relu (décision de Gael, ticket 8ec42b4f).
  const [awaitingReload, setAwaitingReload] = useState(false)
  // Bug C8 (cause commune n° 4, ticket 83b95514) : la règle des autres diagrammes (ticket
  // 8e1b1bc0, `useEditorContent`). Tant que la page porte des modifications non enregistrées
  // — dessin, saisie de l'inspecteur, nom ou description —, une relecture venue d'ailleurs
  // n'est pas passée au composant : l'écran la signale et propose de recharger. Le modèle
  // relu après notre propre enregistrement, lui, est chargé (`awaitingReload`, ticket
  // 8ec42b4f) : il porte les clés définitives des nouvelles relations.
  const content = useEditorContent(hydratedQuery, (dirty || edits.size > 0 || identity !== null) && !awaitingReload)
  const hydrated = content.query
  // Le composant désigne un objet par sa clé seule (celle des nœuds) ; l'API par
  // `type/CLÉ` (ticket 421832ee). Un modèle ne retient pas deux objets de même clé :
  // ses documents (et les objets posés depuis l'ouverture) donnent le type.
  const refs = useRef(new Map<string, string>())
  const documents = (hydrated.data?.documents ?? []) as { data?: { cle?: string; type?: string; nom?: string } }[]
  // Un élément disparu (ticket c152f66b) n'a plus d'objet : l'inspecteur ne le cherche pas. Une
  // relation aux bouts changés (ticket 976a3dc3) existe toujours : elle garde sa fiche.
  const vanishedKeys = new Set(vanishedOf(hydrated.data).filter((v) => !isMoved(v)).map((v) => v.cle))
  for (const d of documents) {
    if (d.data?.cle && d.data.type && !vanishedKeys.has(d.data.cle)) {
      refs.current.set(d.data.cle, `${d.data.type}/${d.data.cle}`)
    }
  }
  // Ce que le composant porte : la lecture tant qu'il n'a rien à perdre (voir `content`).
  const opened = content.opened
  const editorModel = useMemo(() => (opened ? forEditor(opened, t) : undefined), [opened, t])
  // Les relations posées dans une vue : celles du dessin en cours (le composant), sinon
  // celles du modèle tel qu'il a été ouvert. Vue encore inconnue : toutes celles du modèle.
  const placedIn = useCallback(
    (vueId: string | undefined): string[] => {
      type View = { id?: string; connexions?: { relationship?: string }[] }
      type Drawn = { vues?: View[]; relationships?: string[] }
      let drawn: Drawn | undefined
      try {
        drawn = element.current?.save().modele as Drawn | undefined
      } catch {
        drawn = undefined
      }
      drawn ??= hydrated.data as Drawn | undefined
      if (vueId === undefined) return drawn?.relationships ?? []
      const view = drawn?.vues?.find((v) => v.id === vueId)
      return (view?.connexions ?? []).map((c) => c.relationship).filter((k): k is string => Boolean(k))
    },
    [hydrated.data],
  )
  const delegates = useMemo<ArchimateDelegates>(
    () => ({
      // Les relations proposées sont celles entre les objets posés sur la vue courante
      // (`elementsVue`), pas tous ceux du modèle (Gael : « par rapport aux objets sur la
      // zone de travail », ticket da6d73de) ; le serveur n'en propose aucune sous deux objets.
      toolbox: async ({ pointDeVue, vueId, elements, elementsVue }) => {
        currentView.current = vueId
        const ref = (key: string) => refs.current.get(key) ?? key
        const answer = await api.getCartoModelToolbox(
          spaceId,
          branchId,
          slug,
          pointDeVue ?? '',
          (elementsVue ?? elements ?? []).map(ref),
          placedIn(vueId).map(ref),
        )
        return answer.groupes.map((g) => (g.id === RELATIONS_GROUP ? { ...g, libelle: t('cartoToolboxRelations') } : g))
      },
      drop: async (cle) => {
        refreshOnChange.current = true
        const dropped = await api.dropCartoModelObject(spaceId, branchId, slug, cle)
        const data = dropped.objet.data as { cle?: string; type?: string }
        if (data.cle && data.type) refs.current.set(data.cle, `${data.type}/${data.cle}`)
        return dropped
      },
      allowedRelations: async (source, target) => {
        const ref = (key: string) => refs.current.get(key) ?? key
        const answer = await api.listRelationTypes(spaceId, branchId, ref(source), ref(target))
        return answer.types.map((ty) => ({ type: ty.slug, archimate: ty.archimate, libelle: ty.title, schema: ty.type_schema }))
      },
      connect: (source, target) => {
        const ref = (key: string) => refs.current.get(key) ?? key
        return new Promise<ConnectResult | null>((resolve) =>
          setConnecting({ source: ref(source), target: ref(target), resolve }),
        )
      },
      // Toujours fourni : les délégués sont lus à la création du dessin, avant que les droits
      // soient connus ; en lecture seule, le composant ne l'appelle jamais.
      addView: () => new Promise<ArchimateNewView | null>((resolve) => setAddingView({ resolve })),
      // Le collage (ticket 5c7290d2) : un seul appel au serveur, quel que soit le nombre
      // d'objets. Les mêmes objets que la pose, rien n'est créé ; le composant montre ce qui
      // n'a pas été posé, avec la raison traduite ici.
      // La maquette (ticket 4a43e2d2). Un lien dessiné seulement : les types de relation que la
      // règle effective permet entre les types de ses deux bouts ; rien n'est créé.
      allowedGenericRelations: async (source, cible) => {
        const typeOf = (end: { type: string; cle?: string }) => (end.cle ? refs.current.get(end.cle)?.split('/')[0] : undefined) ?? end.type
        return (await api.listCartoModelGenericLinks(spaceId, branchId, slug, typeOf(source), typeOf(cible))).types
      },
      // « Rattacher à un objet » : la fenêtre des processus, sur les objets des types du même
      // type ArchiMate ; l'objet choisi revient comme une pose (il prend la place du générique).
      // Créer l'objet depuis là n'est pas prévu (il se crée par sa fiche, puis on rattache).
      attach: async (generique): Promise<CartoDropResult | null> => {
        const answer = await api.listCartoModelAttachable(spaceId, branchId, slug, generique.archimate, generique.type)
        const chosen = await new Promise<AttachChoice | null>((resolve) =>
          setPicking({ generique, choices: answer.objets, admitted: { archimate: answer.archimate, types: answer.types }, resolve }),
        )
        if (!chosen) return null
        refreshOnChange.current = true
        const ref = `${chosen.type}/${chosen.cle}`
        const dropped = await api.dropCartoModelObject(spaceId, branchId, slug, ref)
        refs.current.set(chosen.cle, ref)
        return dropped
      },
      paste: async (keys, { pointDeVue }) => {
        refreshOnChange.current = true
        const asked = keys.map((key) => ({ key, ref: copiedRefs.get(key) ?? refs.current.get(key) ?? key }))
        const keyOf = new Map(asked.map(({ key, ref }) => [ref, key]))
        const answer = await api.pasteCartoModelObjects(spaceId, branchId, slug, pointDeVue ?? '', asked.map((a) => a.ref))
        for (const { data } of answer.objects) {
          const { cle, type } = data as { cle?: string; type?: string }
          if (cle && type) refs.current.set(cle, `${type}/${cle}`)
        }
        return {
          objects: answer.objects.map(({ chemin, data }) => ({ chemin, data })),
          schemas: answer.schemas,
          rules: answer.rules,
          refused: answer.refused.map(({ ref, code }) => ({
            key: keyOf.get(ref) ?? ref,
            reason: t(`cartoPasteRefused_${code}`),
          })),
        }
      },
    }),
    [spaceId, branchId, slug, t, placedIn],
  )
  const save = useMutation({
    // `retirer` : « Retirer les éléments disparus et enregistrer » (ticket c152f66b).
    mutationFn: (retirer: boolean = false) => {
      if (!element.current) throw new Error('diagramme absent')
      const saved = element.current.save()
      const { graphique, nouvellesRelations } = saved
      const modele = withIdentity(saved.modele, identity)
      const objets = [...edits].map(([ref, edit]) => ({ ref, ...edit }))
      // Seules les relations encore dessinées, avec le type de leur geste : une relation
      // annulée puis retracée sous la même clé à la main n'est pas dite provisoire.
      const cles_provisoires = nouvellesRelations
        .map((r) => r as { cle?: string; type?: string })
        .filter((r) => r.cle && provisional.current.get(r.cle) === r.type)
        .map((r) => r.cle as string)
      return api.saveCartoModel(spaceId, branchId, slug, {
        modele,
        graphique,
        nouvellesRelations,
        objets,
        ...(cles_provisoires.length > 0 ? { cles_provisoires } : {}),
        ...(retirer ? { retirer_disparus: true } : {}),
      })
    },
    // Les saisies de l'inspecteur qui partent avec cet envoi (ticket 8ec42b4f), et le modèle
    // hydraté d'avant l'envoi, pour savoir au retour si le dessin sera rechargé.
    onMutate: () => {
      // Décision de Gael, ticket 8ec42b4f : dessin inerte de l'envoi jusqu'au chargement du
      // modèle relu. Posé ici, et non déduit de `save.isPending` dans un effet : l'envoi et la
      // relecture peuvent finir avant que React ait rendu l'état « en cours ».
      setAwaitingReload(true)
      return { sent: edits, sentIdentity: identity, before: queryClient.getQueryData(hydratedKey) }
    },
    onError: () => setAwaitingReload(false),
    onSuccess: async (_saved, _retirer, { sent, sentIdentity, before }) => {
      setDirty(false)
      // Les relations sont écrites sous leur clé définitive : le modèle relu les porte.
      provisional.current.clear()
      // Seules les saisies parties, et inchangées depuis, sont effacées : l'inspecteur reste
      // utilisable pendant l'aller-retour, et tout vider perdait ce qu'on y avait saisi
      // entre-temps (ticket 8ec42b4f). Une saisie invalide encore en attente bloque toujours.
      const unsent = ([ref, edit]: [string, ObjectEdit]) => sent.get(ref) !== edit
      const pending = new Set([...edits].filter(unsent).map(([ref]) => ref))
      setEdits((current) => new Map([...current].filter(unsent)))
      setInvalid((current) => new Set([...current].filter((ref) => pending.has(ref))))
      // Les nouvelles relations sont désormais des objets : le modèle est réhydraté.
      await Promise.all(
        ['carto-model', 'carto-model-hydrated', 'carto-models', 'carto-objects', 'carto-object', 'draft', 'draftChanges'].map(
          (k) => queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      // Nom et description partis : effacés une fois le modèle relu (plus tôt, l'en-tête
      // repasserait un instant par l'ancien nom), sauf s'ils ont encore changé pendant l'envoi.
      setIdentity((current) => (current === sentIdentity ? null : current))
      // Modèle relu identique (ou relecture en échec) : le dessin n'est pas rechargé, son
      // `onReady` ne viendra pas lever l'inertie.
      if (queryClient.getQueryData(hydratedKey) === before) setAwaitingReload(false)
    },
  })
  const changed = dirty || edits.size > 0 || identity !== null
  const saveable = invalid.size === 0
  useUnsaved(EDITOR_ID, { label: model.data?.name ?? slug, dirty: canWrite && changed, saveable }, () =>
    save.mutateAsync(false),
  )
  // Piège 6 du ticket fe227f74 : une fenêtre ouverte a le clavier, Ctrl+S n'enregistre pas.
  useSaveShortcut(() => EDITOR_ID, { quietWhenDialog: true })
  const data = model.data

  // Un raccourci par bouton (piège 5 : un seul écouteur, retiré au démontage). Un bouton absent
  // sans le droit n'a pas de liaison ; un bouton grisé garde la sienne, qui ne fait rien
  // (piège 7). « Enregistrer » (Ctrl/⌘ + S) et « Rechercher » (Ctrl/⌘ + F) ont les leurs ailleurs.
  // Le retour mène au domaine du modèle quand il est rangé dans un (Gael, 18/12/2026).
  const backTo = origin?.to ?? modelsBack
  // « Légende » (ticket 87a8eec1) : montre ou cache le cartouche de la vue affichée. Permis en
  // lecture seule, où le composant ne fait qu'afficher (rien d'enregistré). L'état est relu
  // dans le composant au moment du geste, pas dans l'écran, qui peut avoir un temps de retard.
  // Sans item, rien à montrer : le composant ne dessine pas de cartouche vide.
  const inspectorToggle = useRef<(() => void) | null>(null)
  const legendUsable = legendView.items.length > 0
  const toggleLegend = () => {
    const drawing = element.current
    if (!drawing?.setLegendShown) return
    drawing.setLegendShown(!(drawing.isLegendShown?.() ?? legendView.shown))
  }
  useShortcuts([
    { shortcut: SHORTCUTS.legend, enabled: legendUsable, run: toggleLegend },
    { shortcut: SHORTCUTS.properties, enabled: Boolean(model.data), run: () => setEditingProperties(true) },
    { shortcut: SHORTCUTS.export, run: () => setExporting(true) },
    { shortcut: SHORTCUTS.expose, run: () => exposeControls.current?.expose() },
    { shortcut: SHORTCUTS.snapshots, run: () => exposeControls.current?.openList() },
    { shortcut: SHORTCUTS.help, run: () => window.open(wikiUrl('archimate'), '_blank', 'noopener,noreferrer') },
    { shortcut: SHORTCUTS.keys, run: () => setShowKeys(true) },
    { shortcut: SHORTCUTS.stretch, run: toggleStretch },
    { shortcut: SHORTCUTS.back, run: () => navigate(backTo) },
    { shortcut: SHORTCUTS.toolbox, run: () => toggleToolbox(element.current) },
    { shortcut: SHORTCUTS.inspector, run: () => inspectorToggle.current?.() },
  ])
  const keyText = useShortcutText()
  const shortcutRows = [
    { name: t('cartoModelSave'), keys: modText('S') },
    { name: t('diagramSearch'), keys: modText('F') },
    { name: t('diagramFit'), keys: keyText(SHORTCUTS.fit) },
    { name: t('cartoLegendToggle'), keys: keyText(SHORTCUTS.legend) },
    { name: t('cartoModelProperties'), keys: keyText(SHORTCUTS.properties) },
    { name: t('exportMenu'), keys: keyText(SHORTCUTS.export) },
    { name: t('snapshotExpose'), keys: keyText(SHORTCUTS.expose) },
    { name: t('snapshotListName'), keys: keyText(SHORTCUTS.snapshots) },
    { name: t('wikiHelp'), keys: keyText(SHORTCUTS.help) },
    { name: t('cartoModelStretch'), keys: keyText(SHORTCUTS.stretch) },
    { name: t('cartoBackToModels'), keys: keyText(SHORTCUTS.back) },
    { name: t('cartoToolboxToggle'), keys: keyText(SHORTCUTS.toolbox) },
    { name: t('cartoInspectorToggle'), keys: keyText(SHORTCUTS.inspector) },
    { name: t('shortcutsTitle'), keys: keyText(SHORTCUTS.keys) },
  ]
  const shownName = identity?.name ?? data?.name ?? slug
  const shownDescription = identity?.description ?? data?.description ?? ''
  // Un modèle incohérent ne s'ouvre pas : ses problèmes sont nommés.
  const refused = problemsOf(hydrated.error)
  // Les disparus nommés par le refus d'enregistrement (objet supprimé pendant que le modèle
  // était ouvert), sinon ceux de l'ouverture ; le refus ne montre plus alors ses codes.
  const vanishedOnSave = vanishedOfError(save.error)
  const vanished = vanishedOnSave.length > 0 ? vanishedOnSave : vanishedOf(hydrated.data)
  const vanishedErrorKeys = vanished.map((v) => v.cle)
  const saveProblems = vanishedOnSave.length > 0 ? [] : problemsOf(save.error)
  // Le problème traduit (comme sur la page d'une décision), avec l'endroit du fichier ;
  // le code brut seulement s'il n'a pas de libellé.
  const problemLine = (p: Problem): string => fileProblemLine(t, p)
  const refusal: ObjectRefusal | null =
    save.error instanceof ApiRequestError && save.error.body.error === 'carto_model_object_refused'
      ? { key: String(save.error.body.error_args?.key ?? ''), problems: saveProblems }
      : null
  // L'élément générique ou le lien dessiné sélectionné seul : relu dans le dessin en cours
  // (son nom change sur le dessin), avec le titre de son type et le nom de ses bouts.
  const names = new Map(documents.filter((d) => d.data?.cle).map((d) => [d.data!.cle!, d.data!.nom || d.data!.cle!]))
  const generic = genericOf(selection, element.current, displayedView(), {
    typeTitle: (slug) => types.data?.types.find((ty) => ty.slug === slug)?.title || slug,
    archimate: (name) => catalog.data?.types.find((a) => a.name === name)?.label ?? name,
    objectName: (key) => names.get(key) ?? key,
  })
  const cultureControls: CultureControls = {
    codes: cultureView.codes,
    shown: cultureView.shown,
    canEdit: canWrite,
    setShown: (culture) => element.current?.setDisplayedCulture?.(culture),
    labelsOf: (key) => element.current?.getLabels?.(key) ?? {},
    setLabel: (culture, key, text) => {
      element.current?.setLabel?.(culture, key, text)
      setLabelsRead((n) => n + 1)
    },
  }
  // Les marques de l'objet sélectionné, posées et relues dans le composant (ticket 87a8eec1).
  const legendControls: LegendControls = {
    items: legendView.items,
    canEdit: canWrite,
    marksOf: (target) => element.current?.getElementLegend?.(target) ?? [],
    setMarks: (target, ids) => element.current?.setElementLegend?.(target, ids),
  }
  // La couleur de fond de la note sélectionnée (ticket b7963f48) : la palette du composant,
  // jamais recopiée ; la couleur relue dans le composant (un clic droit la change aussi).
  const noteColorControls: NoteColorControls = {
    palette: element.current?.getNoteColors?.() ?? [],
    canEdit: canWrite,
    colorOf: (noteId) => element.current?.getNoteColor?.(noteId) ?? null,
    setColor: (noteId, color) => element.current?.setNoteColor?.(noteId, color),
  }
  const legendTitle = legendUsable
    ? withShortcut(legendView.shown ? t('cartoLegendHide') : t('cartoLegendShow'), keyText(SHORTCUTS.legend))
    : t('cartoLegendEmpty')
  const legendTool = (
    <button
      type="button"
      className="btn btn-sm diagram-frame-tool"
      title={legendTitle}
      aria-pressed={legendView.shown}
      disabled={!legendUsable}
      onClick={toggleLegend}
    >
      <Icon name="legend" />
      {t('cartoLegendToggle')}
    </button>
  )
  const hydratedKeys = hydrated.data as { elements?: unknown[]; relationships?: unknown[] } | undefined
  const summary = {
    name: data?.name ?? slug,
    elements: counts?.elements ?? hydratedKeys?.elements?.length ?? 0,
    relationships: counts?.relationships ?? hydratedKeys?.relationships?.length ?? 0,
  }
  return (
    <main className={stretched ? `carto-model-page ${STRETCHED_CLASS}` : 'carto-model-page'}>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={MODELS_TAB_PATH}>{t('cartoTabModels')}</Link> › {data?.name ?? slug}
      </div>
      <div className="page-head">
        {/* Titre et pastilles sur une seule ligne, la description dans « Propriétés » (Gael,
            12/12/2026 : « gagner de l'espace sur la vue de travail », « remonte tous les tags et
            pose-les à droite en laissant deux centimètres entre les deux »). */}
        <div className="carto-model-head">
          <h1 className="page-title" title={shownDescription || undefined}>
            {shownName}
          </h1>
          <div className="carto-type-head">
            {data?.id ? <span className="pill carto-key">{data.id}</span> : null}
            {data?.rules_name ? (
              <span className="carto-prop-chip">{t('cartoModelRules', { name: data.rules_name })}</span>
            ) : null}
            {data?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
            {data?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
            {!canWrite ? <span className="badge badge-muted">{t('cartoReadOnly')}</span> : null}
            {/* Le domaine de la cartographie où il est rangé (ticket 6de133fd). */}
            <DomainChip spaceId={spaceId} branchId={branchId} member={{ type: 'carto_modele', id: slug }} title={shownName} canPlace={canPlace} />
          </div>
        </div>
        {/* Les boutons en icônes (Gael, 16/12/2026) : le nom accessible reste celui des boutons
            texte, l'infobulle y ajoute le raccourci. */}
        <div className="page-actions" role="toolbar" aria-label={t('cartoModelActions')}>
          {changed ? <span className="carto-changed">{t('cartoModelChanged')}</span> : null}
          <WikiHelp topic="archimate" icon shortcut={keyText(SHORTCUTS.help)} />
          {data ? (
            <IconButton
              icon="properties"
              label={t('cartoModelProperties')}
              tooltip={withShortcut(t('cartoModelProperties'), keyText(SHORTCUTS.properties))}
              onClick={() => setEditingProperties(true)}
            />
          ) : null}
          {/* Export (ticket db06b8e6) : ce qui est enregistré, pas les modifications en cours. */}
          <IconButton
            icon="export"
            label={t('exportMenu')}
            tooltip={withShortcut(changed ? `${t('exportMenu')} — ${t('exportSavedOnly')}` : t('exportMenu'), keyText(SHORTCUTS.export))}
            onClick={() => setExporting(true)}
          />
          {/* Exposer sur un site tiers (ticket 713ea657) : un cliché de la version publiée. */}
          <ExposeButton
            spaceId={spaceId}
            branchId={branchId}
            genre="modeles"
            docKey={slug}
            name={data?.name ?? slug}
            currentView={displayedView}
            icons
            controls={exposeControls}
            exposeShortcut={keyText(SHORTCUTS.expose)}
            listShortcut={keyText(SHORTCUTS.snapshots)}
          />
          <IconButton
            icon="keyboard"
            label={t('shortcutsTitle')}
            tooltip={withShortcut(t('shortcutsTitle'), keyText(SHORTCUTS.keys))}
            onClick={() => setShowKeys(true)}
          />
          <StretchButton stretched={stretched} onToggle={toggleStretch} shortcut={keyText(SHORTCUTS.stretch)} />
          {/* Ouvert depuis un autre écran (thème, Documentation) : le retour y ramène. */}
          <BackLink to={modelsBack} icon={{ label: t('cartoBackToModels') }} shortcut={keyText(SHORTCUTS.back)}>
            {t('cartoBackToModels')}
          </BackLink>
          {canWrite ? (
            <SaveIconButton busy={save.isPending} disabled={!changed || !saveable} onClick={() => save.mutate(false)} />
          ) : null}
        </div>
      </div>
      {showKeys ? <ShortcutsDialog rows={shortcutRows} onClose={() => setShowKeys(false)} /> : null}
      {editingProperties && data ? (
        <ManagedCulturesProvider value={managedOrNull(managedCultures.data?.cultures)}>
          <ModelPropertiesDialog
            initial={{ name: shownName, description: shownDescription }}
            readOnly={!canWrite}
            cultures={
              element.current?.countLabels
                ? { initial: cultureView.codes, count: (culture) => element.current?.countLabels?.(culture) ?? 0 }
                : undefined
            }
            legend={
              element.current?.setLegend
                ? { initial: legendView.items, count: (id) => element.current?.countLegendMarks?.(id) ?? 0 }
                : undefined
            }
            onApply={(next, codes, items) => {
              // La légende d'abord : un refus du composant (item invalide) lève ici et laisse la
              // fenêtre ouverte, sans avoir rien appliqué d'autre. Le composant la garde dans le
              // modèle et signale la modification (`changed`) : elle part avec « Enregistrer ».
              if (items) element.current?.setLegend?.(items)
              // Revenu aux valeurs enregistrées : plus rien en attente pour « Enregistrer ».
              const same = next.name === data.name && next.description === (data.description ?? '').trim()
              setIdentity(same ? null : next)
              // Les cultures vont au composant, qui les garde dans le modèle et signale la
              // modification (`changed`) : elles partent avec « Enregistrer ».
              if (codes) element.current?.setCultures?.(codes)
              setEditingProperties(false)
            }}
            onClose={() => setEditingProperties(false)}
          >
            <DiagramTagsSection spaceId={spaceId} branchId={branchId} diagram={{ kind: 'modeles', slug }} readOnly={!canWrite} />
          </ModelPropertiesDialog>
        </ManagedCulturesProvider>
      ) : null}
      {exporting ? (
        <DiagramExportDialog
          spaceId={spaceId}
          branchId={branchId}
          kind="modeles"
          diagramKey={slug}
          name={data?.name ?? slug}
          onClose={() => setExporting(false)}
        />
      ) : null}
      <ErrorList messages={model.error ? errorMessages(t, model.error) : []} />
      <ErrorList messages={hydrated.error && refused.length === 0 ? errorMessages(t, hydrated.error) : []} />
      {refused.length > 0 ? (
        <ErrorList
          messages={[
            t('errors.carto_model_invalid'),
            ...refused.map(problemLine),
          ]}
        />
      ) : null}
      <ErrorList
        messages={
          save.error
            ? [
                ...errorMessages(t, save.error),
                ...saveProblems.map(problemLine),
              ]
            : []
        }
      />
      {notPlaced ? (
        <p className="carto-in-use" role="note">
          {t('cartoModelFocusNotPlaced', { key: notPlaced })}
        </p>
      ) : null}
      {/* Décision de Gael, ticket 8e1b1bc0 : dessin gardé, changement venu d'ailleurs signalé.
          « Recharger » abandonne aussi les saisies de l'inspecteur, le nom et la description. */}
      <ChangedElsewhereNotice
        show={content.changedElsewhere}
        onReload={() => {
          setEdits(new Map())
          setInvalid(new Set())
          setIdentity(null)
          content.reload()
        }}
      />
      <VanishedBanner items={vanished} canWrite={canWrite} busy={save.isPending} onRemove={() => save.mutate(true)} />
      {hydrated.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {opened && editorModel ? (
        // Ticket 98d1dddd (Gael : « la partie propertygrid est beaucoup trop large, étends
        // plus le diagramme ») : le diagramme prend 82 % au départ (reprise : « réduis la
        // propertyGrid de droite de 10 % », 80 % avant). Nouvel identifiant à chaque
        // changement : une largeur retenue avec l'ancien partage n'est pas reprise.
        <SplitPane
          id="carto-model-inspector-3"
          defaultRatio={0.82}
          // La boîte à outils, dans le composant, se replie déjà ; la grille aussi (08/12/2026).
          collapsible="right"
          collapseLabel={t('dslProperties')}
          toggleRef={inspectorToggle}
          left={
            <ModelDiagram
              hydrated={editorModel}
              // Les disparus du bandeau, en rouge sur le dessin (ticket 838c15e1) ; vide après
              // leur retrait. La marque « non traduit » reste : on traduit ici (ticket 378c7cfb).
              objectsInError={vanishedErrorKeys}
              relationStyles={relationStyles}
              tools={legendTool}
              onLegendChange={(change) => setLegendView({ items: change.items, shown: change.affichee })}
              delegates={delegates}
              readOnly={!canWrite}
              related={related}
              // Décision de Gael, ticket 8ec42b4f : dessin inerte pendant l'enregistrement et
              // la relecture du modèle. `save.isPending` aussi : un dessin rechargé pendant
              // l'envoi (relecture du compagnon) lève `awaitingReload` à son `onReady`.
              frozen={save.isPending || awaitingReload}
              onChanged={() => {
                setDirty(true)
                // Un générique se relit dans le dessin ; une note aussi, dont la couleur change par
                // le clic droit du composant ou une annulation (ticket b7963f48).
                if (selection?.generique || selection?.kind === 'note') setDrawn((n) => n + 1)
                if (refreshOnChange.current) {
                  refreshOnChange.current = false
                  // Le composant signale la modification avant d'avoir rangé la connexion
                  // dans la vue : la boîte est redemandée au tour suivant.
                  window.setTimeout(() => void element.current?.refreshToolbox?.(), 0)
                }
              }}
              onReady={(ready) => {
                element.current = ready
                setCultureView({ codes: ready.getCultures?.() ?? [], shown: ready.getDisplayedCulture?.() ?? null })
                // Relue après chaque chargement, « Enregistrer » compris (piège 4) : rien de périmé.
                setLegendView({ items: ready.getLegend?.() ?? [], shown: ready.isLegendShown?.() ?? false })
                const wanted = viewToRestore.current
                viewToRestore.current = undefined
                setAwaitingReload(false)
                setDirty(false)
                setSelection(null)
                setCounts(null)
                const focus = focusOnOpen.current
                focusOnOpen.current = null
                // La suite est rendue au diagramme, qui centre le dessin une fois la vue ouverte
                // (ticket b9d9e405). À l'arrivée seulement : après « Enregistrer », le modèle relu
                // passe ici aussi mais le diagramme ne lit pas ce retour (rien ne bouge).
                // Repli volontaire : une vue disparue du modèle relu (supprimée entre-temps)
                // ne s'ouvre pas, le dessin reste sur la première vue.
                const opening =
                  wanted && ready.editor?.currentVue?.id !== wanted
                    ? ready.setCurrentVue?.(wanted).catch(() => undefined)
                    : undefined
                return Promise.resolve(opening).then(async () => {
                  if (!focus) return true
                  // `select` ouvre une vue qui place l'objet si la vue affichée ne le place pas ;
                  // faux si aucune ne le place. Un objet demandé à l'écran prime : pas de
                  // recentrage après lui, il en sortirait.
                  try {
                    const found = await ready.select(focus)
                    setNotPlaced(found ? null : focus)
                    return !found
                  } catch {
                    setNotPlaced(focus)
                    return true
                  }
                })
              }}
              // Bug 6b5aa6d4 : un élément retiré (page quittée, passage en lecture seule) n'est
              // plus appelé ; on retombe sur le modèle relu.
              onDetached={() => {
                // Élément recréé : la vue retenue est celle du moment (l'élément retiré a pu
                // perdre son éditeur : `currentView`).
                viewToRestore.current ??= displayedView()
                element.current = null
              }}
              onCopy={() => {
                copiedRefs.clear()
                for (const [key, ref] of refs.current) copiedRefs.set(key, ref)
              }}
              onCultureChange={(change) => setCultureView({ codes: change.cultures, shown: change.culture_affichee })}
              onSelection={(next) => {
                setSelection(next)
                // Rien de sélectionné : le modèle, compté tel qu'il est dessiné.
                if (!next.kind && element.current) {
                  const drawn = element.current.save().modele as { elements?: unknown[]; relationships?: unknown[] }
                  setCounts({ elements: drawn.elements?.length ?? 0, relationships: drawn.relationships?.length ?? 0 })
                }
              }}
            />
          }
          right={
            <aside className="carto-model-inspector" aria-label={t('pgInspDiagram')}>
              <ModelInspector
                spaceId={spaceId}
                branchId={branchId}
                selection={selection}
                objectRef={selection?.cle ? refs.current.get(selection.cle) : undefined}
                model={summary}
                edits={edits}
                readOnly={!canWrite}
                refusal={refusal}
                onEdit={onEdit}
                onInvalid={onInvalid}
                generic={generic}
                onAttach={(nodeId) => void element.current?.attachGeneric?.(nodeId)}
                onAssociate={(connectionId) => void element.current?.associateLink?.(connectionId)}
                onRenameGeneric={(target, name) => renameGeneric(element.current, target, name)}
                cultures={cultureControls}
                legend={legendControls}
                noteColors={noteColorControls}
                // La page d'un modèle n'est que son dessin : les colonnes de contrats qui le
                // référencent (ticket 682eb892) vont sous son résumé, dans la grille de droite,
                // là où le modèle se décrit quand rien n'est sélectionné.
                modelExtra={<ReferencingColumnsSection spaceId={spaceId} branchId={branchId} kind="modele" targetRef={slug} />}
              />
            </aside>
          }
        />
      ) : null}
      {addingView ? (
        <AddViewDialog
          viewpoints={catalog.data?.viewpoints ?? []}
          onResolve={(view) => {
            addingView.resolve(view)
            setAddingView(null)
          }}
        />
      ) : null}
      {picking ? (
        <AttachDialog
          spaceId={spaceId}
          branchId={branchId}
          choices={picking.choices}
          admitted={picking.admitted}
          canCreate={false}
          reload={async () =>
            (await api.listCartoModelAttachable(spaceId, branchId, slug, picking.generique.archimate, picking.generique.type)).objets
          }
          onChoose={(chosen) => {
            picking.resolve(chosen)
            setPicking(null)
          }}
          onCancel={() => {
            picking.resolve(null)
            setPicking(null)
          }}
        />
      ) : null}
      {connecting ? (
        <ConnectDialog
          spaceId={spaceId}
          branchId={branchId}
          slug={slug}
          source={connecting.source}
          target={connecting.target}
          placed={new Set(placedIn(currentView.current))}
          pending={new Set(pendingKeys(element.current))}
          canWriteModel={canWrite}
          onResolve={(result, generated) => {
            if (generated) provisional.current.set(generated.key, generated.type)
            // Les relations reprises sont désormais connues du modèle : leur type aussi.
            for (const r of result?.relations ?? []) {
              const data = r.data as { cle?: string; type?: string }
              if (r.chemin && data.cle && data.type) refs.current.set(data.cle, `${data.type}/${data.cle}`)
            }
            if (result?.relations?.length) refreshOnChange.current = true
            connecting.resolve(result)
            setConnecting(null)
          }}
        />
      ) : null}
    </main>
  )
}

/** Le modèle rendu par le composant, avec le nom et la description changés dans « Propriétés »
 *  (le composant ne les édite pas : sans cela, il renverrait ceux d'avant). Description vide :
 *  retirée, le serveur n'écrit pas de description vide. */
function withIdentity(modele: Record<string, unknown>, identity: ModelIdentity | null): Record<string, unknown> {
  if (!identity) return modele
  const rest: Record<string, unknown> = { ...modele, nom: identity.name }
  delete rest.description
  return identity.description ? { ...rest, description: identity.description } : rest
}

type DiagramShape = {
  labelTarget?: unknown
  businessObject?: { hostGeneric?: unknown; hostNodeId?: string; hostConnexionId?: string }
}

/** Renomme un élément générique ou un lien dessiné (Gael, 15/12/2026 : le renommer dans la
 *  property grid, pas seulement par double-clic). Le composant (0.15.0) n'a pas de méthode
 *  publique pour cela : on passe par `modeling.updateLabel` du dessin, la commande même que le
 *  double-clic exécute. Elle entre donc dans l'historique (annuler), et le composant émet
 *  `changed`. Un nom vide retire le nom, comme sur le dessin. Faux si l'élément est introuvable. */
export function renameGeneric(element: ArchimateElement | null, target: GenericSelection, name: string): boolean {
  const diagram = element?.editor?.getDiagram()
  if (!diagram) return false
  const registry = diagram.get('elementRegistry') as { filter: (fn: (shape: DiagramShape) => boolean) => DiagramShape[] }
  const [shape] = registry.filter((s) => {
    const b = s.businessObject
    if (s.labelTarget || !b || b.hostGeneric === undefined) return false
    return target.kind === 'node' ? b.hostNodeId === target.id : b.hostConnexionId === target.id
  })
  if (!shape) return false
  const modeling = diagram.get('modeling') as { updateLabel: (shape: DiagramShape, text: string | null) => void }
  modeling.updateLabel(shape, name.trim() || null)
  return true
}

/** Les clés des relations nouvelles pas encore enregistrées (le composant les garde). */
function pendingKeys(element: ArchimateElement | null): string[] {
  try {
    return (element?.save().nouvellesRelations ?? []).map((r) => String((r as { cle?: string }).cle ?? ''))
  } catch {
    return []
  }
}

type Problem = { code: string; detail: string; field: string }

/** Un objet proposé par « Rattacher à un objet ». */
type AttachChoice = { cle: string; nom: string; type: string }

type DrawnNode = { id: string; element?: string; generique?: ArchimateGeneric; enfants?: DrawnNode[] }
type DrawnConnection = { id: string; generique?: ArchimateGeneric; de: string; vers: string }
type DrawnView = { id: string; noeuds?: DrawnNode[]; connexions?: DrawnConnection[] }

/** L'élément générique ou le lien dessiné seulement sélectionné seul (ticket 4a43e2d2), lu dans
 *  le dessin en cours ; null pour toute autre sélection. La vue affichée d'abord : un même
 *  identifiant de nœud peut servir dans deux vues. */
export function genericOf(
  selection: DiagramSelection | null,
  element: ArchimateElement | null,
  viewId: string | undefined,
  label: { typeTitle: (slug: string) => string; archimate: (name: string) => string; objectName: (key: string) => string },
): GenericSelection | null {
  if (!selection?.generique || !selection.viewElementId || (selection.elements?.length ?? 1) > 1 || !element) return null
  if (selection.kind !== 'node' && selection.kind !== 'connection') return null
  let views: DrawnView[]
  try {
    views = ((element.save().modele as { vues?: DrawnView[] }).vues ?? []) as DrawnView[]
  } catch {
    return null
  }
  const id = selection.viewElementId
  const ordered = [...views.filter((v) => v.id === viewId), ...views.filter((v) => v.id !== viewId)]
  const walk = (nodes: DrawnNode[] = []): DrawnNode[] => nodes.flatMap((n) => [n, ...walk(n.enfants)])
  for (const view of ordered) {
    const nodes = walk(view.noeuds)
    const drawn = selection.kind === 'node' ? nodes.find((n) => n.id === id) : view.connexions?.find((c) => c.id === id)
    const generique = drawn?.generique
    if (!drawn || !generique) continue
    const base = { id, typeTitle: label.typeTitle(generique.type), archimate: label.archimate(generique.archimate), nom: generique.nom }
    if (selection.kind === 'node') return { kind: 'node', ...base }
    const link = drawn as DrawnConnection
    const end = (nodeId: string) => nodes.find((n) => n.id === nodeId)
    const nameOf = (node: DrawnNode | undefined) =>
      node?.element ? label.objectName(node.element) : node?.generique ? node.generique.nom || label.typeTitle(node.generique.type) : ''
    const [from, to] = [end(link.de), end(link.vers)]
    return { kind: 'connection', ...base, source: nameOf(from), cible: nameOf(to), objects: Boolean(from?.element && to?.element) }
  }
  return null
}

/** Les problèmes nommés d'un refus de l'API (modèle incohérent, relation refusée). */
function problemsOf(error: unknown): Problem[] {
  return error instanceof ApiRequestError && Array.isArray(error.body.error_args?.problems)
    ? (error.body.error_args.problems as Problem[])
    : []
}

/** Replie ou rouvre la boîte à outils du composant (raccourci F3). urban-archimate 0.17.1 n'a
 * pas d'API publique pour elle : on actionne ses propres boutons (« Masquer » dans la boîte,
 * « Afficher » quand elle est repliée), dans sa racine d'ombre ouverte, ce qui garde son état
 * et ses rappels exacts. Écarté : basculer la classe `ua-toolbox-repliee` à la main, qui
 * laisserait le bouton « Afficher » invisible. Si le composant change ses classes, F3 ne fait
 * plus rien, sans erreur. */
function toggleToolbox(element: HTMLElement | null) {
  const root = element?.shadowRoot
  if (!root) return
  const folded = root.querySelector('.ua-toolbox-repliee') !== null
  const button = root.querySelector<HTMLButtonElement>(folded ? '.ua-toolbox-rouvrir' : '.ua-toolbox-replier')
  button?.click()
}
