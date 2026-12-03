import { useCallback, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link } from 'react-router-dom'
import type { CartoSequenceFlowTool, CartoSequenceReference, CartoSequenceToolbox } from '../apiClient'
import { MarkdownView } from '../components/MarkdownView'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import type { Schema } from '../propertyGrid/controls'
import { sheetUiSchema } from '../propertyGrid/uischema'
import { cartoObjectPath } from './ObjectsTab'
import { SequenceDescriptionEditor } from './SequenceDescription'
import { SEQUENCE_ARROWS, SEQUENCE_BLOCKS } from './urbanSequence'
import type { SequenceItem, SequenceParticipant, SequencePatch } from './urbanSequence'

// Le panneau de propriétés d'une séquence (epic « Cartographie — diagrammes de séquence ») :
// la fenêtre intégrée du composant urban-sequence est empêchée, Ossie montre l'élément
// sélectionné dans la property grid de l'application (variante « inspector » de la fiche
// commune, comme l'inspecteur du diagramme d'un modèle). Chaque modification repart aussitôt
// au composant par `apply(id, patch)` ; elle n'est écrite qu'à « Enregistrer ».
// - participant : libellé, type (participant / acteur), objet de la cartographie qu'il
//   représente (`items.<alias>.objet`, n'importe quel type d'objet), ou aucun ;
// - message : émetteur, destinataire, libellé, flèche, relation Flux qu'il porte
//   (`items.<id>.flux`), ou aucune, avec un lien vers sa fiche ;
// - note : position, texte ; bloc : type et libellé de chaque branche ;
// - pour tous : la description Markdown (`items.<id>.description`), rédigée avec BlockNote.

type Values = Record<string, unknown>

interface Props {
  selection: SequenceItem[]
  participants: SequenceParticipant[]
  /** Les choix d'objets et de relations Flux (absent en lecture seule). */
  tools: CartoSequenceToolbox | undefined
  /** Les objets et relations cités par la séquence, noms à jour. */
  references: CartoSequenceReference[]
  readOnly: boolean
  /** Montré quand rien n'est sélectionné. */
  summary: ReactNode
  onApply: (id: string, patch: SequencePatch) => void
  onAddBranch: (blockId: string) => void
  onUnwrap: (blockId: string) => void
  onRemove: (id: string) => void
}

export function SequenceInspector({ selection, summary, ...props }: Props) {
  const { t } = useTranslation()
  if (selection.length === 0) return <>{summary}</>
  if (selection.length > 1) {
    return (
      <section className="stack pg-inspector-panel" aria-label={t('cartoSeqMulti', { count: selection.length })}>
        <div className="pg-head">
          <h3 className="pg-head-title">{t('cartoSeqMulti', { count: selection.length })}</h3>
          {props.readOnly ? null : <p className="pg-head-doc">{t('cartoSeqMultiHint')}</p>}
        </div>
      </section>
    )
  }
  const item = selection[0]
  return <ItemInspector key={item.id} item={item} {...props} />
}

/** Le texte d'une description de l'annexe. */
function descriptionOf(item: SequenceItem): string {
  return typeof item.extend?.description === 'string' ? item.extend.description : ''
}

function refOf(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

/** Ce que montre la grille d'un élément, à plat (une ligne par champ). */
function valuesOf(item: SequenceItem): Values {
  switch (item.kind) {
    case 'participant':
      return { id: item.id, label: item.label || undefined, type: item.type, objet: refOf(item.extend?.objet) }
    case 'message':
      return {
        id: item.id,
        from: item.from,
        to: item.to,
        label: item.label || undefined,
        arrow: item.arrow,
        flux: refOf(item.extend?.flux),
      }
    case 'note':
      return { id: item.id, position: item.position, participants: item.participants.join(', '), text: item.text || undefined }
    case 'block':
      return {
        id: item.id,
        blockType: item.type,
        ...Object.fromEntries(item.branches.map((b, i) => [`branch_${i}`, b.label || undefined])),
      }
  }
}

/** La modification à renvoyer au composant : les champs qui ont changé. */
export function patchOf(item: SequenceItem, before: Values, after: Values): SequencePatch | null {
  const changed = (name: string) => (before[name] ?? '') !== (after[name] ?? '')
  const text = (name: string) => (typeof after[name] === 'string' ? (after[name] as string) : '')
  const patch: SequencePatch = {}
  const extend: Record<string, unknown> = {}
  if (changed('label')) patch.label = text('label')
  if (item.kind === 'participant') {
    if (changed('type') && after.type) patch.type = String(after.type)
    if (changed('objet')) extend.objet = refOf(after.objet) ?? null
  } else if (item.kind === 'message') {
    if (changed('from') && after.from) patch.from = String(after.from)
    if (changed('to') && after.to) patch.to = String(after.to)
    if (changed('arrow') && after.arrow) patch.arrow = after.arrow as SequencePatch['arrow']
    if (changed('flux')) extend.flux = refOf(after.flux) ?? null
  } else if (item.kind === 'note') {
    if (changed('text')) patch.text = text('text')
    if (changed('position') && after.position) patch.position = after.position as SequencePatch['position']
  } else {
    if (changed('blockType') && after.blockType) patch.type = String(after.blockType)
    const branches = item.branches.map((_, i) => (changed(`branch_${i}`) ? { label: text(`branch_${i}`) } : null))
    if (branches.some(Boolean)) patch.branches = branches
  }
  if (Object.keys(extend).length > 0) patch.extend = extend
  return Object.keys(patch).length > 0 ? patch : null
}

/** Un choix parmi des références (`type/CLÉ`) ; la valeur actuelle reste proposée même si
 *  elle n'est plus dans la liste (objet supprimé : le serveur le signale). */
function refChoice(t: TFunction, current: string | undefined, choices: { ref: string; label: string }[], names: Map<string, string>, unset: string): Schema {
  const values = choices.map((c) => c.ref)
  const labels: Record<string, string> = Object.fromEntries(choices.map((c) => [c.ref, c.label]))
  if (current && !values.includes(current)) {
    values.unshift(current)
    labels[current] = names.get(current) ?? t('cartoSeqUnknownRef', { ref: current })
  }
  if (values.length === 0) return { type: 'string', 'x-unset': unset }
  return { type: 'string', enum: values, 'x-labels': labels, 'x-unset': unset }
}

/** Une extrémité de relation (`type/CLÉ`, ou clé seule) désigne-t-elle cet objet ? */
function sameObject(end: string | null, ref: string): boolean {
  if (!end) return false
  return end === ref || (!end.includes('/') && ref.endsWith(`/${end}`))
}

/** Les relations proposées pour un message : quand l'émetteur et le destinataire portent
 *  chacun un objet de la cartographie, seules celles qui relient ces deux objets (dans un
 *  sens ou dans l'autre : une réponse remonte la même relation). Sinon toutes. Gael
 *  (03/12/2026) : « il faut filtrer sur les relations qui existent ». */
export function flowsBetween(flux: CartoSequenceFlowTool[], from: string | undefined, to: string | undefined): CartoSequenceFlowTool[] {
  if (!from || !to) return flux
  return flux.filter(
    (f) => (sameObject(f.source, from) && sameObject(f.target, to)) || (sameObject(f.source, to) && sameObject(f.target, from)),
  )
}

function enumOf(values: readonly string[], label: (v: string) => string): Schema {
  // Une énumération vide n'est pas un schéma valide : un simple texte à la place.
  if (values.length === 0) return { type: 'string' }
  return { type: 'string', enum: [...values], 'x-labels': Object.fromEntries(values.map((v) => [v, label(v)])) }
}

function ItemInspector({
  item,
  participants,
  tools,
  references,
  readOnly,
  onApply,
  onAddBranch,
  onUnwrap,
  onRemove,
}: Omit<Props, 'selection' | 'summary'> & { item: SequenceItem }) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  const names = useMemo(() => {
    const out = new Map<string, string>(references.map((r) => [r.ref, r.nom]))
    for (const o of tools?.objets ?? []) out.set(o.ref, o.name)
    for (const f of tools?.flux ?? []) out.set(f.ref, f.name)
    return out
  }, [references, tools])
  const values = valuesOf(item)
  const participantChoice = enumOf(
    participants.map((p) => p.id),
    (id) => participants.find((p) => p.id === id)?.label || id,
  )
  const properties: Record<string, Schema> = { id: { type: 'string' } }
  let required: string[] = []
  if (item.kind === 'participant') {
    properties.label = { type: 'string' }
    properties.type = enumOf(['participant', 'actor'], (v) => t(`cartoSeqParticipantType_${v}`))
    properties.objet = refChoice(
      t,
      refOf(values.objet),
      (tools?.objets ?? []).map((o) => ({ ref: o.ref, label: t('cartoSeqObjectChoice', { name: o.name, type: o.type_label }) })),
      names,
      t('cartoSeqNoObject'),
    )
    required = ['type']
  } else if (item.kind === 'message') {
    properties.from = participantChoice
    properties.to = participantChoice
    properties.label = { type: 'string' }
    properties.arrow = enumOf(SEQUENCE_ARROWS, (v) => t(`cartoSeqArrow_${v.replace(/-/g, '_')}`))
    const objectOf = (id: unknown) => refOf(participants.find((p) => p.id === id)?.extend?.objet)
    properties.flux = refChoice(
      t,
      refOf(values.flux),
      flowsBetween(tools?.flux ?? [], objectOf(values.from), objectOf(values.to)).map((f) => ({
        ref: f.ref,
        label: t('cartoSeqFlowChoice', { name: f.name, source: f.source_name ?? f.source ?? '?', target: f.target_name ?? f.target ?? '?' }),
      })),
      names,
      t('cartoSeqNoFlow'),
    )
    required = ['from', 'to', 'arrow']
  } else if (item.kind === 'note') {
    properties.position = enumOf(['left', 'right', 'over'], (v) => t(`cartoSeqPosition_${v}`))
    properties.participants = { type: 'string' }
    properties.text = { type: 'string' }
    required = ['position']
  } else {
    properties.blockType = enumOf(SEQUENCE_BLOCKS, (v) => t(`cartoSeqBlock_${v}`))
    item.branches.forEach((_, i) => {
      properties[`branch_${i}`] = { type: 'string' }
    })
    required = ['blockType']
  }
  const schema: Schema = { type: 'object', required, properties }
  const fields = Object.keys(properties)
  const label = (name: string) => {
    const branch = /^branch_(\d+)$/.exec(name)
    return branch ? t('cartoSeqField_branch', { n: Number(branch[1]) + 1 }) : t(`cartoSeqField_${name}`)
  }
  const uischema = sheetUiSchema([{ label: t(`cartoSeqKind_${item.kind}`), names: fields }], label)
  const onChange = useCallback(
    (next: Values) => {
      const patch = patchOf(item, valuesOf(item), next)
      if (patch) onApply(item.id, patch)
    },
    [item, onApply],
  )
  const objet = item.kind === 'participant' ? refOf(values.objet) : undefined
  const flux = item.kind === 'message' ? refOf(values.flux) : undefined
  const title = titleOf(t, item)
  const description = descriptionOf(item)
  const canBranch = item.kind === 'block' && ['alt', 'par', 'critical'].includes(item.type)
  return (
    <section className="stack pg-inspector-panel" aria-label={t('cartoSeqProps', { id: item.id })}>
      <div className="pg-head">
        <h3 className="pg-head-title">
          {title}
          <span className="pg-head-key">{item.id}</span>
        </h3>
        <p className="pg-head-doc">{t(item.kind === 'participant' ? `cartoSeqParticipantType_${item.type}` : `cartoSeqKind_${item.kind}`)}</p>
        {objet ? (
          <Link to={cartoObjectPath(objet)} className="link-strong small">
            {t('cartoSeqOpenObject', { name: names.get(objet) ?? objet })}
          </Link>
        ) : null}
        {flux ? (
          <Link to={cartoObjectPath(flux)} className="link-strong small">
            {t('cartoSeqOpenFlow', { name: names.get(flux) ?? flux })}
          </Link>
        ) : null}
      </div>
      <PropertySheet
        schema={schema}
        uischema={uischema}
        data={values}
        saved={values}
        readOnly={readOnly}
        locked={['id', 'participants']}
        variant="inspector"
        foldable
        label={t('cartoSeqProps', { id: item.id })}
        onChange={onChange}
      />
      <section className="stack-tight carto-seq-description" aria-label={t('cartoSeqDescription')}>
        <h4 className="carto-dmn-tool-group-title">{t('cartoSeqDescription')}</h4>
        {readOnly ? (
          description ? (
            <MarkdownView markdown={description} label={t('cartoSeqDescriptionOf', { id: item.id })} />
          ) : (
            <p className="muted small">{t('cartoSeqDescriptionNone')}</p>
          )
        ) : (
          <SequenceDescriptionEditor
            itemId={item.id}
            value={description}
            onChange={(markdown) => onApply(item.id, { extend: { description: markdown.trim() === '' ? null : markdown } })}
          />
        )}
      </section>
      {!readOnly ? (
        <div className="row carto-seq-item-actions">
          {canBranch ? (
            <button type="button" className="btn btn-sm" onClick={() => onAddBranch(item.id)}>
              {t('cartoSeqAddBranch')}
            </button>
          ) : null}
          {item.kind === 'block' ? (
            <button type="button" className="btn btn-sm" onClick={() => onUnwrap(item.id)}>
              {t('cartoSeqUnwrap')}
            </button>
          ) : null}
          {confirming ? (
            <>
              <button type="button" className="btn btn-sm btn-danger" onClick={() => onRemove(item.id)}>
                {t('cartoDeleteModelYes')}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                {t('cancelEdit')}
              </button>
            </>
          ) : (
            <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
              {t('cartoSeqRemove')}
            </button>
          )}
        </div>
      ) : null}
    </section>
  )
}

/** Le titre du panneau : ce que l'élément affiche dans le dessin. */
function titleOf(t: TFunction, item: SequenceItem): string {
  switch (item.kind) {
    case 'participant':
      return item.label || item.id
    case 'message':
      return item.label || t('cartoSeqKind_message')
    case 'note':
      return item.text || t('cartoSeqKind_note')
    case 'block':
      return item.branches[0]?.label ? `${t(`cartoSeqBlock_${item.type}`)} · ${item.branches[0].label}` : t(`cartoSeqBlock_${item.type}`)
  }
}
