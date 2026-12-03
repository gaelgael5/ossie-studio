import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { CartoSequenceDiagramReference, CartoSequenceObjectTool } from '../apiClient'
import { asciiLower } from '../slug'
import { ArchimateIcon } from './ArchimateIcon'
import { Dialog } from './DialogParts'
import { cartoObjectPath } from './ObjectsTab'
import { groupByType } from './SequenceToolbox'
import type { SequenceDiagramExtend, SequenceObjectReference } from './urbanSequence'

// Les objets liés au diagramme entier d'une séquence (ticket d5c307a2, urban-sequence 1.0.0) :
// une liste d'objets de la cartographie, sans rôle, qui s'ajoute à l'objet détaillé
// (`detaille`, inchangé). Ils vivent dans l'entrée du composant pour le diagramme,
// `diagram.references`, au format du composant `{ cle, type, nom }` (même convention que les
// rattachements BPMN et DMN : clé de l'objet, son type dans Ossie, nom lisible). La zone
// « Objets liés » est dans les propriétés du diagramme, visible sans sélection : « Ajouter »
// ouvre le choix parmi tous les objets de l'espace (rangés par type comme la boîte à outils),
// « Retirer » sur chaque ligne ; chaque changement passe par `updateDiagram` du composant.
//
// Le lien d'un participant ou d'un message (ticket 481c0dc1) est au même format, dans la clé
// du composant `reference` de son entrée d'annexe : les mêmes fonctions le lisent
// (`asReference`, `targetOf`), et les noms à jour s'appliquent de la même façon à l'ouverture
// (`withCurrentNames`). Il se choisit dans la property grid (`SequenceInspector.tsx`).

/** Les entrées de `references` telles que le composant les rend (une annexe écrite à la main
 *  peut en porter d'incomplètes : elles restent listées, pour être retirées). */
export function referencesOf(extend: SequenceDiagramExtend | null | undefined): unknown[] {
  const references = extend?.references
  return Array.isArray(references) ? references : []
}

/** Une référence complète (`cle` et `type` renseignés) ; null sinon. */
export function asReference(entry: unknown): SequenceObjectReference | null {
  if (!entry || typeof entry !== 'object') return null
  const { cle, type, nom } = entry as Record<string, unknown>
  if (typeof cle !== 'string' || !cle.trim() || typeof type !== 'string' || !type.trim()) return null
  return typeof nom === 'string' ? { cle, type, nom } : { cle, type }
}

/** `type/CLÉ` tel qu'écrit dans la référence. */
export function writtenRef(reference: SequenceObjectReference): string {
  return `${reference.type}/${reference.cle}`
}

/** Les objets liés trouvés par le serveur à l'ouverture, par `type/CLÉ` tel qu'écrit. */
export type FoundReferences = Map<string, CartoSequenceDiagramReference>

export function foundReferences(current: CartoSequenceDiagramReference[]): FoundReferences {
  return new Map(current.map((r) => [`${r.type}/${r.cle}`, r]))
}

/** L'objet que désigne une référence : celui trouvé par le serveur (même règle que BPMN : par
 *  son type et sa clé, sinon par sa clé seule), sinon `type/CLÉ` tel qu'écrit. */
export function targetOf(reference: SequenceObjectReference, found: FoundReferences): string {
  return found.get(writtenRef(reference))?.ref ?? writtenRef(reference)
}

/** La liste avec un objet de plus ; null s'il y est déjà (rien ne change, rien n'est envoyé). */
export function withReference(entries: unknown[], added: SequenceObjectReference, found: FoundReferences): unknown[] | null {
  const wanted = writtenRef(added)
  const present = entries.some((entry) => {
    const reference = asReference(entry)
    return reference !== null && targetOf(reference, found) === wanted
  })
  return present ? null : [...entries, added]
}

/** L'annexe à ouvrir, les noms des objets liés au diagramme et des liens des items
 *  (`items.<id>.reference`) remis à jour d'après le serveur (la source du nom est l'objet
 *  Ossie) : l'éditeur les applique avant `setSource`, le marqueur du composant montre le nom
 *  à jour. `current` : ce que le serveur a trouvé (`diagram_references`, `item_references`).
 *  La même annexe si aucun nom ne change. */
export function withCurrentNames(
  extend: Record<string, unknown> | null,
  current: CartoSequenceDiagramReference[],
): Record<string, unknown> | null {
  if (!extend || current.length === 0) return extend
  const found = foundReferences(current)
  const renamed = (entry: unknown): unknown => {
    const reference = asReference(entry)
    const now = reference ? found.get(writtenRef(reference)) : undefined
    if (!reference || !now?.ref || !now.nom || now.nom === reference.nom) return entry
    return { ...(entry as Record<string, unknown>), nom: now.nom }
  }
  let next = extend
  const diagram = extend.diagram
  if (diagram && typeof diagram === 'object') {
    const entries = referencesOf(diagram as SequenceDiagramExtend)
    const references = entries.map(renamed)
    if (references.some((r, i) => r !== entries[i])) {
      next = { ...next, diagram: { ...(diagram as Record<string, unknown>), references } }
    }
  }
  const items = extend.items
  if (items && typeof items === 'object') {
    let changed = false
    const entries = Object.entries(items as Record<string, unknown>).map(([id, entry]) => {
      if (!entry || typeof entry !== 'object') return [id, entry]
      const { reference } = entry as Record<string, unknown>
      const now = renamed(reference)
      if (now === reference) return [id, entry]
      changed = true
      return [id, { ...(entry as Record<string, unknown>), reference: now }]
    })
    if (changed) next = { ...next, items: Object.fromEntries(entries) as Record<string, unknown> }
  }
  return next
}

interface Props {
  /** Les entrées de `diagram.references`, telles que le composant les rend. */
  entries: unknown[]
  /** Ce que le serveur a trouvé à l'ouverture (noms à jour, objets introuvables). */
  found: FoundReferences
  /** Les objets de l'espace (`…/outils`) ; absent en lecture seule. */
  objects: CartoSequenceObjectTool[] | undefined
  readOnly: boolean
  /** L'éditeur est ouvert : on peut y ajouter. */
  disabled?: boolean
  onAdd: (tool: CartoSequenceObjectTool) => void
  onRemove: (index: number) => void
}

export function SequenceLinkedObjects({ entries, found, objects, readOnly, disabled = false, onAdd, onRemove }: Props) {
  const { t } = useTranslation()
  const [choosing, setChoosing] = useState(false)
  const tools = new Map((objects ?? []).map((o) => [o.ref, o]))
  const linked = new Set(
    entries.map(asReference).filter((r): r is SequenceObjectReference => r !== null).map((r) => targetOf(r, found)),
  )
  return (
    <section className="stack-tight carto-seq-links" aria-label={t('cartoSeqLinks')}>
      <div className="row carto-seq-links-head">
        <h4 className="carto-dmn-tool-group-title">{t('cartoSeqLinksCount', { count: linked.size })}</h4>
        {!readOnly ? (
          <button
            type="button"
            className="btn btn-sm"
            disabled={disabled || objects === undefined}
            onClick={() => setChoosing(true)}
          >
            {t('cartoSeqLinksAdd')}
          </button>
        ) : null}
      </div>
      <p className="muted small">{t('cartoSeqLinksHint')}</p>
      {entries.length === 0 ? <p className="muted small">{t('cartoSeqLinksNone')}</p> : null}
      {entries.length > 0 ? (
        <ul className="carto-seq-links-list">
          {entries.map((entry, index) => {
            const reference = asReference(entry)
            if (reference === null) {
              const label = t('cartoSeqLinkInvalid', { n: index + 1 })
              return (
                <li key={`invalide-${index}`} className="carto-seq-link">
                  <span className="carto-model-warn">{label}</span>
                  {!readOnly ? (
                    <RemoveButton label={t('cartoSeqLinkRemoveOf', { name: label })} onClick={() => onRemove(index)} />
                  ) : null}
                </li>
              )
            }
            const server = found.get(writtenRef(reference))
            const tool = tools.get(targetOf(reference, found))
            // Objet introuvable : signalé par le serveur à l'ouverture, ou absent des objets de l'espace.
            const ref = server ? server.ref : (tool?.ref ?? null)
            const name = reference.nom || server?.nom || tool?.name || reference.cle
            return (
              <li key={`${writtenRef(reference)}-${index}`} className="carto-seq-link">
                <span className="carto-seq-link-text">
                  {ref ? (
                    <Link to={cartoObjectPath(ref)} className="link-strong">
                      {name}
                    </Link>
                  ) : (
                    <span>{name}</span>
                  )}
                  <span className="muted small">{` · ${tool?.type_label ?? reference.type} · `}</span>
                  <span className="mono muted small">{reference.cle}</span>
                  {ref ? null : <span className="carto-model-warn small">{` ${t('cartoSeqLinkUnknown')}`}</span>}
                </span>
                {!readOnly ? (
                  <RemoveButton label={t('cartoSeqLinkRemoveOf', { name })} onClick={() => onRemove(index)} />
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      {choosing ? (
        <LinkObjectDialog
          objects={objects ?? []}
          linked={linked}
          onChoose={(tool) => {
            setChoosing(false)
            onAdd(tool)
          }}
          onClose={() => setChoosing(false)}
        />
      ) : null}
    </section>
  )
}

function RemoveButton({ label, onClick }: { label: string; onClick: () => void }) {
  const { t } = useTranslation()
  return (
    <button type="button" className="btn btn-sm" aria-label={label} onClick={onClick}>
      {t('cartoSeqLinkRemove')}
    </button>
  )
}

/** Le choix d'un objet de l'espace, rangé par type comme la boîte à outils ; les objets déjà
 *  liés sont marqués. */
function LinkObjectDialog({
  objects,
  linked,
  onChoose,
  onClose,
}: {
  objects: CartoSequenceObjectTool[]
  linked: Set<string>
  onChoose: (tool: CartoSequenceObjectTool) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [chosen, setChosen] = useState<string | null>(null)
  const needle = asciiLower(search.trim())
  const shown = objects.filter((o) => !needle || asciiLower(`${o.name} ${o.key} ${o.type_label}`).includes(needle))
  const picked = objects.find((o) => o.ref === chosen)
  return (
    <Dialog title={t('cartoSeqLinksTitle')} onClose={onClose}>
      <p className="muted">{t('cartoSeqLinksDialogHint')}</p>
      <input
        type="search"
        className="input"
        aria-label={t('cartoSeqObjectsSearch')}
        placeholder={t('cartoSeqObjectsSearch')}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      {shown.length === 0 ? <p className="muted small">{t('cartoSeqObjectsEmpty')}</p> : null}
      <div className="stack carto-attach-groups" role="listbox" aria-label={t('cartoSeqLinksTitle')}>
        {groupByType(shown).map((group) => (
          <section key={group.type} aria-label={group.label} className="carto-attach-group">
            <h3 className="carto-detail-title">
              {group.icon ? <ArchimateIcon svg={group.icon} /> : null} {group.label}{' '}
              <span className="muted small">{t('cartoAttachCount', { count: group.tools.length })}</span>
            </h3>
            <ul className="carto-pick-list">
              {group.tools.map((tool) => (
                <li key={tool.ref}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={tool.ref === chosen}
                    className={`carto-pick${tool.ref === chosen ? ' active' : ''}`}
                    onClick={() => setChosen(tool.ref)}
                  >
                    <span>
                      {tool.name}
                      {linked.has(tool.ref) ? <span className="muted small">{` · ${t('cartoSeqLinkAlready')}`}</span> : null}
                    </span>
                    <span className="mono muted small">{tool.key}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t('cancelEdit')}
        </button>
        <button type="button" className="btn btn-primary" disabled={!picked} onClick={() => picked && onChoose(picked)}>
          {t('cartoSeqLinksConfirm')}
        </button>
      </div>
    </Dialog>
  )
}
