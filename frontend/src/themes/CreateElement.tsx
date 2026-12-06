import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ThemeDetail, ThemeLocalDocumentDetail, ThemeReference } from '../apiClient'
import { NewDecisionDialog } from '../cartographie/DecisionDialogs'
import { Dialog } from '../cartographie/DialogParts'
import { NewModelDialog } from '../cartographie/NewModelDialog'
import { NewProcessDialog } from '../cartographie/ProcessDialogs'
import { NewSequenceDialog } from '../cartographie/SequenceDialogs'
import { detailChoices } from '../cartographie/detailStandards'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { DialogFoot, DialogForm, NewDocumentDialog } from '../documentation/dialogs'
import { DOCUMENTATION_QUERY } from '../documentation/paths'
import { errorMessages } from '../errors'
import {
  CREATE,
  DIAGRAM_ARCHIMATE,
  DIAGRAM_BPMN,
  DIAGRAM_DMN,
  DIAGRAM_SEQUENCE,
  diagramKind,
  type KindCan,
} from '../kindRights'
import { useThemesRefresh } from './dialogs'

// « Créer » dans l'écran d'un thème (ticket 628de858). Gael : « Je peux également ajouter
// d'autres objets de tout type. Vu du thème c'est moi qui les crée, mais en réalité ils
// sont bien rangés dans les bons répertoires aux bons endroits. »
//
// Chaque catégorie reprend **sa** fenêtre de création (mêmes champs, mêmes règles) :
// l'élément est enregistré à son emplacement habituel, puis l'écran du thème ajoute sa
// référence — seulement si l'enregistrement a réussi. Abandonner ne laisse rien. Deux cas
// à part : l'objet de la cartographie, dont la création est un écran (sa fiche, qui
// dépend du type) et s'ouvre avec le retour au thème ; et le document **local au thème**,
// rangé dans le répertoire du thème et non dans `documentation/`.

/** Ce qu'on peut créer depuis un thème, dans l'ordre du menu. */
export const CREATE_KINDS = ['carto_objet', 'carto_modele', 'sequence', 'processus', 'decision', 'document', 'link', 'local'] as const
export type CreateKind = (typeof CREATE_KINDS)[number]

/** Les catégories qui se créent dans une fenêtre, sur l'écran du thème. */
export type DialogKind = Exclude<CreateKind, 'carto_objet'>

/** Ce qu'il faut pouvoir écrire pour créer chaque catégorie (en plus des thèmes). */
const NEEDS: Record<CreateKind, string | null> = {
  carto_objet: 'cartographie:write',
  carto_modele: 'cartographie:write',
  sequence: 'cartographie:write',
  processus: 'cartographie:write',
  decision: 'cartographie:write',
  document: 'documentation:write',
  link: 'documentation:write',
  local: null,
}

// Les diagrammes suivent les droits par genre (ticket 6aee9bd6) : « ajouter » sur leur type,
// dont le repli est `cartographie:write` (la valeur de `NEEDS`).
const DIAGRAM_OF: Partial<Record<CreateKind, string>> = {
  carto_modele: DIAGRAM_ARCHIMATE,
  sequence: DIAGRAM_SEQUENCE,
  processus: DIAGRAM_BPMN,
  decision: DIAGRAM_DMN,
}

/** Les catégories que la personne peut créer, d'après ses capacités et, pour un diagramme,
 * ses droits par genre (`can`, absent : les capacités seules). */
export function creatableKinds(capabilities: string[], can?: KindCan): CreateKind[] {
  return CREATE_KINDS.filter((kind) => {
    const diagram = DIAGRAM_OF[kind]
    if (diagram && can) return can(diagramKind(diagram), CREATE)
    return NEEDS[kind] === null || capabilities.includes(NEEDS[kind]!)
  })
}

/** Le bouton « Créer » et son menu : une entrée par catégorie. */
export function CreateMenu({ kinds, onChoose }: { kinds: CreateKind[]; onChoose: (kind: CreateKind) => void }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  if (kinds.length === 0) return null
  return (
    <div
      className="topnav-dropdown"
      onKeyDown={(e) => {
        if (e.key === 'Escape') setOpen(false)
      }}
    >
      <button type="button" className="btn" aria-haspopup="true" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {t('themeCreateElement')}
        {' ▾'}
      </button>
      {open ? (
        <div className="topnav-dropdown-menu theme-create-menu" role="menu" aria-label={t('themeCreateElement')}>
          {kinds.map((kind) => (
            <button
              key={kind}
              type="button"
              role="menuitem"
              className="btn btn-sm theme-create-item"
              onClick={() => {
                setOpen(false)
                onChoose(kind)
              }}
            >
              {t(`themeCreateKind.${kind}`)}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  )
}

interface Where {
  spaceId: string
  branchId: string
}

/** La fenêtre en attendant ce qu'il faut lire pour créer (listes, clés déjà prises). */
function Pending({ title, error, onClose }: { title: string; error: unknown; onClose: () => void }) {
  const { t } = useTranslation()
  return (
    <Dialog title={title} onClose={onClose}>
      {error ? <ErrorList messages={errorMessages(t, error)} /> : <p className="muted">{t('loading')}</p>}
    </Dialog>
  )
}

/**
 * La fenêtre de création d'une catégorie, celle de son écran habituel. `onCreated` reçoit
 * la référence de l'élément enregistré ; le document local au thème, lui, n'est pas une
 * référence : `onLocalCreated` le reçoit.
 */
export function CreateElementDialog({
  spaceId,
  branchId,
  theme,
  kind,
  onClose,
  onCreated,
  onLocalCreated,
}: Where & {
  theme: ThemeDetail
  kind: DialogKind
  onClose: () => void
  onCreated: (reference: ThemeReference) => void
  onLocalCreated: (document: ThemeLocalDocumentDetail) => void
}) {
  const where = { spaceId, branchId }
  if (kind === 'carto_modele') return <NewModel {...where} onClose={onClose} onCreated={onCreated} />
  if (kind === 'sequence') return <NewSequence {...where} onClose={onClose} onCreated={onCreated} />
  if (kind === 'processus') return <NewProcess {...where} onClose={onClose} onCreated={onCreated} />
  if (kind === 'decision') return <NewDecision {...where} onClose={onClose} onCreated={onCreated} />
  if (kind === 'local') return <NewLocalDocumentDialog {...where} theme={theme} onClose={onClose} onCreated={onLocalCreated} />
  return <NewDocumentationDocument {...where} nature={kind === 'link' ? 'link' : 'local'} onClose={onClose} onCreated={onCreated} />
}

type Creation = Where & { onClose: () => void; onCreated: (reference: ThemeReference) => void }

// Les fenêtres de la cartographie attendent ce que leur onglet lit : les clés déjà prises,
// et les objets qu'un diagramme peut détailler. Mêmes clés de lecture que les onglets : ce
// qui est déjà lu n'est pas relu.

function useObjects({ spaceId, branchId }: Where) {
  return useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
}

function NewModel({ spaceId, branchId, onClose, onCreated }: Creation) {
  const { t } = useTranslation()
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    staleTime: Infinity,
  })
  const models = useQuery({
    queryKey: ['carto-models', spaceId, branchId],
    queryFn: () => api.listCartoModels(spaceId, branchId),
  })
  if (!catalog.data || !models.data) {
    return <Pending title={t('cartoNewModelTitle')} error={catalog.error ?? models.error} onClose={onClose} />
  }
  return (
    <NewModelDialog
      spaceId={spaceId}
      branchId={branchId}
      catalog={catalog.data}
      rules={models.data.rules}
      taken={new Set(models.data.models.map((m) => m.slug))}
      onClose={onClose}
      onCreated={(created) => onCreated({ type: 'carto_modele', id: created.slug })}
    />
  )
}

function NewSequence({ spaceId, branchId, onClose, onCreated }: Creation) {
  const { t } = useTranslation()
  const objects = useObjects({ spaceId, branchId })
  const sequences = useQuery({
    queryKey: ['carto-sequences', spaceId, branchId],
    queryFn: () => api.listCartoSequences(spaceId, branchId),
  })
  if (!objects.data || !sequences.data) {
    return <Pending title={t('cartoNewSequenceTitle')} error={objects.error ?? sequences.error} onClose={onClose} />
  }
  return (
    <NewSequenceDialog
      spaceId={spaceId}
      branchId={branchId}
      choices={detailChoices(objects.data.objects, 'sequence')}
      taken={new Set(sequences.data.sequences.map((s) => s.key))}
      onClose={onClose}
      onCreated={(created) => onCreated({ type: 'sequence', id: created.key })}
    />
  )
}

function NewProcess({ spaceId, branchId, onClose, onCreated }: Creation) {
  const { t } = useTranslation()
  const objects = useObjects({ spaceId, branchId })
  const processes = useQuery({
    queryKey: ['carto-processes', spaceId, branchId],
    queryFn: () => api.listCartoProcesses(spaceId, branchId),
  })
  if (!objects.data || !processes.data) {
    return <Pending title={t('cartoNewProcessTitle')} error={objects.error ?? processes.error} onClose={onClose} />
  }
  return (
    <NewProcessDialog
      spaceId={spaceId}
      branchId={branchId}
      choices={detailChoices(objects.data.objects, 'bpmn')}
      taken={new Set(processes.data.processes.map((p) => p.key))}
      onClose={onClose}
      onCreated={(created) => onCreated({ type: 'processus', id: created.key })}
    />
  )
}

function NewDecision({ spaceId, branchId, onClose, onCreated }: Creation) {
  const { t } = useTranslation()
  const objects = useObjects({ spaceId, branchId })
  const decisions = useQuery({
    queryKey: ['carto-decisions', spaceId, branchId],
    queryFn: () => api.listCartoDecisions(spaceId, branchId),
  })
  if (!objects.data || !decisions.data) {
    return <Pending title={t('cartoNewDecisionTitle')} error={objects.error ?? decisions.error} onClose={onClose} />
  }
  return (
    <NewDecisionDialog
      spaceId={spaceId}
      branchId={branchId}
      choices={detailChoices(objects.data.objects, 'dmn')}
      taken={new Set(decisions.data.decisions.map((d) => d.key))}
      onClose={onClose}
      onCreated={(created) => onCreated({ type: 'decision', id: created.key })}
    />
  )
}

/** Un document de l'espace Documentation (local ou lien externe) : sa fenêtre habituelle,
 *  avec le choix du répertoire ; il est rangé dans `documentation/`. */
function NewDocumentationDocument({
  spaceId,
  branchId,
  nature,
  onClose,
  onCreated,
}: Where & { nature: 'local' | 'link'; onClose: () => void; onCreated: (reference: ThemeReference) => void }) {
  const { t } = useTranslation()
  const tree = useQuery({
    queryKey: [DOCUMENTATION_QUERY, spaceId, branchId],
    queryFn: () => api.getDocumentationTree(spaceId, branchId),
  })
  if (!tree.data) {
    return (
      <Pending
        title={t(nature === 'link' ? 'documentationNewLinkTitle' : 'documentationNewDocumentTitle')}
        error={tree.error}
        onClose={onClose}
      />
    )
  }
  return (
    <NewDocumentDialog
      spaceId={spaceId}
      branchId={branchId}
      nature={nature}
      directories={tree.data.directories}
      directory=""
      onClose={onClose}
      onCreated={(created) => {
        onClose()
        onCreated({ type: 'documentation', id: created.id })
      }}
    />
  )
}

/** Un document local au thème : son titre, d'où vient son nom de fichier (modifiable
 *  avant de valider). Il est rangé dans le répertoire du thème. */
function NewLocalDocumentDialog({
  spaceId,
  branchId,
  theme,
  onClose,
  onCreated,
}: Where & { theme: ThemeDetail; onClose: () => void; onCreated: (document: ThemeLocalDocumentDetail) => void }) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const names = useLabelSlug()
  const taken = theme.documents.some((d) => d.slug === names.finalSlug)
  const create = useMutation({
    mutationFn: () => api.createThemeLocalDocument(spaceId, branchId, theme.slug, { slug: names.finalSlug, title: names.label.trim() }),
    onSuccess: async (created) => {
      await refresh()
      onClose()
      onCreated(created)
    },
  })
  return (
    <DialogForm title={t('themeNewLocalTitle')} onClose={onClose} onSubmit={() => create.mutate()}>
      <p className="muted">{t('themeNewLocalIntro', { path: `themes/${theme.slug}/` })}</p>
      <LabelSlugFields idPrefix="theme-local" state={names} labelText={t('documentationFieldTitle')} slugText={t('documentationFieldSlug')} />
      {taken ? <span className="field-error">{t('themeNewLocalTaken')}</span> : null}
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <DialogFoot
        busy={create.isPending}
        busyText={t('documentationCreating')}
        submitText={t('documentationCreate')}
        disabled={!names.label.trim() || !names.finalSlug || taken}
        onClose={onClose}
      />
    </DialogForm>
  )
}
