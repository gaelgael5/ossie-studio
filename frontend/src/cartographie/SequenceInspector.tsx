import { useCallback, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link } from 'react-router'
import type { CartoSequenceFlowTool, CartoSequenceReference, CartoSequenceToolbox } from '../apiClient'
import { MarkdownView } from '../components/MarkdownView'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import type { Schema } from '../propertyGrid/controls'
import { sheetUiSchema } from '../propertyGrid/uischema'
import { cartoObjectPath } from './ObjectsTab'
import { SequenceDescriptionEditor } from './SequenceDescription'
import { asReference, targetOf } from './SequenceLinks'
import type { FoundReferences } from './SequenceLinks'
import { brToLines, linesToBr, sameLines, sameText } from './sequenceText'
import { SequenceIconChoices } from './SequenceIconField'
import type { IconChoice } from './SequenceIconField'
import { SEQUENCE_ARROWS, SEQUENCE_BLOCKS, iconOf } from './urbanSequence'
import type { SequenceItem, SequenceObjectReference, SequenceParticipant, SequencePatch } from './urbanSequence'

// Le panneau de propriétés d'une séquence (epic « Cartographie — diagrammes de séquence ») :
// la fenêtre intégrée du composant urban-sequence est empêchée, Ossie montre l'élément
// sélectionné dans la property grid de l'application (variante « inspector » de la fiche
// commune, comme l'inspecteur du diagramme d'un modèle). Chaque modification repart aussitôt
// au composant par `apply(id, patch)` ; elle n'est écrite qu'à « Enregistrer ».
// - participant : libellé, type (participant / acteur), objet de la cartographie qu'il
//   représente (n'importe quel type d'objet), ou aucun ;
// - message : émetteur, destinataire, libellé, flèche, relation Flux qu'il porte, ou aucune,
//   avec un lien vers sa fiche ;
// - note : position, texte ; bloc : type et libellé de chaque branche ;
// - pour tous : la description Markdown (`items.<id>.description`), rédigée avec BlockNote.
// Le lien d'un participant ou d'un message est la clé du composant `reference` de son entrée
// d'annexe, `{ cle, type, nom }` (ticket 481c0dc1) : la grille la pose et la retire par
// `apply(id, { extend: { reference } })`, et le marqueur du composant suit sans recharger.
// L'icône d'un participant (feature 23c300db, epic 35d47731) est la clé `icon` de son entrée
// d'annexe, seule source (décision de Gael du 18/12/2026 : « proposée au lien, puis
// modifiable ») : la section « Icône » la choisit parmi le catalogue de l'espace ou la retire
// (`null`). Lier un participant **sans icône** à un objet dont le type en porte une la pose
// dans le même patch que le lien : un seul geste pour l'annulation et pour « modifié ». Un
// participant qui a déjà une icône garde la sienne ; retirer le lien ne retire pas l'icône.

type Values = Record<string, unknown>

/** Un texte sur plusieurs lignes saisi tel quel (pas en Markdown) : Entrée va à la ligne,
 *  la saisie se valide en quittant le champ ou par Ctrl/⌘+Entrée. Mermaid accepte `<br/>`
 *  dans le libellé d'un participant ou d'un message et dans le texte d'une note (le
 *  composant les découpe en lignes au dessin) ; pas dans le libellé d'une branche de bloc,
 *  qui reste une ligne. */
const MULTILINE: Schema = { type: 'string', 'x-plain-lines': true }

/** La valeur de la grille pour une `reference` sans clé ou sans type (écrite à la main) :
 *  montrée pour être remplacée ou retirée. */
const INCOMPLETE_REFERENCE = '#incomplete'

interface Props {
  selection: SequenceItem[]
  participants: SequenceParticipant[]
  /** Les choix d'objets et de relations Flux (absent en lecture seule). */
  tools: CartoSequenceToolbox | undefined
  /** Les objets et relations cités par la séquence, noms à jour. */
  references: CartoSequenceReference[]
  /** Les références trouvées par le serveur à l'ouverture (objet désigné, nom à jour). */
  found: FoundReferences
  /** Le catalogue d'icônes de l'espace, trié par nom (absent : aucune proposée). */
  icons?: IconChoice[]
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

/** La valeur de la grille pour le lien d'un item : l'objet que désigne sa `reference`
 *  (`type/CLÉ`, celui trouvé par le serveur s'il l'a retrouvé par sa clé seule), une valeur à
 *  part pour une référence incomplète, rien sans lien. */
export function linkValue(item: SequenceItem, found: FoundReferences): string | undefined {
  const raw = item.extend?.reference as unknown
  if (raw === undefined || raw === null) return undefined
  const reference = asReference(raw)
  return reference ? targetOf(reference, found) : INCOMPLETE_REFERENCE
}

/** Ce que montre la grille d'un élément, à plat (une ligne par champ). Les champs `objet` et
 *  `flux` montrent le lien (`reference`) d'un participant et d'un message. */
function valuesOf(item: SequenceItem, found: FoundReferences, drafts: Values = {}): Values {
  // Un texte multiligne se montre en lignes (`<br/>` du Mermaid → saut de ligne). La saisie
  // en cours (`drafts`) reste affichée tant qu'elle ne diffère du texte du composant que par
  // la rognure : sinon une espace tapée en fin de ligne s'effacerait à la frappe (bug 8a86d291).
  const lines = (name: string, raw: string): string | undefined => {
    const draft = drafts[name]
    const shown = typeof draft === 'string' && sameLines(draft, raw) ? draft : brToLines(raw)
    return shown || undefined
  }
  switch (item.kind) {
    case 'participant':
      return { id: item.id, label: lines('label', item.label), type: item.type, objet: linkValue(item, found) }
    case 'message':
      return {
        id: item.id,
        from: item.from,
        to: item.to,
        label: lines('label', item.label),
        arrow: item.arrow,
        flux: linkValue(item, found),
      }
    case 'note':
      return { id: item.id, position: item.position, participants: item.participants.join(', '), text: lines('text', item.text) }
    case 'block':
      return {
        id: item.id,
        blockType: item.type,
        ...Object.fromEntries(item.branches.map((b, i) => [`branch_${i}`, b.label || undefined])),
      }
  }
}

/** La modification à renvoyer au composant : les champs qui ont changé. Un lien changé
 *  devient la `reference` de l'objet choisi (`referenceFor`), ou `null` pour la retirer. */
export function patchOf(
  item: SequenceItem,
  before: Values,
  after: Values,
  referenceFor: (ref: string) => SequenceObjectReference | null,
  /** L'icône du type de l'objet choisi (`type/CLÉ`), au catalogue, ou rien. */
  proposedIcon: (ref: string) => string | null | undefined = () => null,
): SequencePatch | null {
  const changed = (name: string) => (before[name] ?? '') !== (after[name] ?? '')
  const text = (name: string) => (typeof after[name] === 'string' ? (after[name] as string) : '')
  const link = (name: string) => {
    const ref = refOf(after[name])
    return ref && ref !== INCOMPLETE_REFERENCE ? referenceFor(ref) : null
  }
  const patch: SequencePatch = {}
  const extend: Record<string, unknown> = {}
  // Libellé et texte de note : comparés après normalisation des deux côtés (`<br>` et
  // `<br/>` sont le même texte), écrits avec `<br/>` et sans saut de ligne réel. Un texte
  // inchangé n'est donc jamais réécrit.
  const changedText = (name: string) => !sameText(String(before[name] ?? ''), String(after[name] ?? ''))
  if (changedText('label')) patch.label = linesToBr(text('label'))
  if (item.kind === 'participant') {
    if (changed('type') && after.type) patch.type = String(after.type)
    if (changed('objet')) {
      extend.reference = link('objet')
      // L'icône proposée au lien : seulement pour un participant qui n'en a pas.
      const icon = extend.reference && !iconOf(item.extend) ? proposedIcon(String(after.objet)) : null
      if (icon) extend.icon = icon
    }
  } else if (item.kind === 'message') {
    if (changed('from') && after.from) patch.from = String(after.from)
    if (changed('to') && after.to) patch.to = String(after.to)
    if (changed('arrow') && after.arrow) patch.arrow = after.arrow as SequencePatch['arrow']
    if (changed('flux')) extend.reference = link('flux')
  } else if (item.kind === 'note') {
    if (changedText('text')) patch.text = linesToBr(text('text'))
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
function refChoice(
  t: TFunction,
  current: string | undefined,
  choices: { ref: string; label: string; group?: string }[],
  names: Map<string, string>,
  unset: string,
): Schema {
  const values = choices.map((c) => c.ref)
  const labels: Record<string, string> = Object.fromEntries(choices.map((c) => [c.ref, c.label]))
  // Rangés par groupe (le type de l'objet) : la grille montre un filtre et une arborescence
  // (Gael, 04/12/2026). Sans groupe : liste simple.
  const groups: Record<string, string> = Object.fromEntries(choices.filter((c) => c.group).map((c) => [c.ref, c.group as string]))
  if (current && !values.includes(current)) {
    values.unshift(current)
    labels[current] = names.get(current) ?? t('cartoSeqUnknownRef', { ref: current })
  }
  if (values.length === 0) return { type: 'string', 'x-unset': unset }
  const schema: Schema = { type: 'string', enum: values, 'x-labels': labels, 'x-unset': unset }
  if (Object.keys(groups).length > 0) schema['x-groups'] = groups
  return schema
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

/** La référence `{ cle, type, nom }` de l'objet ou de la relation Flux choisi (`type/CLÉ`) :
 *  d'après la boîte à outils, sinon ce que le serveur a trouvé, sinon la désignation seule. */
export function referenceFrom(
  ref: string,
  tools: CartoSequenceToolbox | undefined,
  found: FoundReferences,
): SequenceObjectReference {
  const tool = tools?.objets.find((o) => o.ref === ref) ?? tools?.flux.find((f) => f.ref === ref)
  if (tool) return tool.name ? { cle: tool.key, type: tool.type, nom: tool.name } : { cle: tool.key, type: tool.type }
  const known = [...found.values()].find((r) => r.ref === ref)
  if (known) return known.nom ? { cle: known.cle, type: known.type, nom: known.nom } : { cle: known.cle, type: known.type }
  const cut = ref.lastIndexOf('/')
  return { cle: ref.slice(cut + 1), type: ref.slice(0, Math.max(cut, 0)) }
}

function ItemInspector({
  item,
  participants,
  tools,
  references,
  found,
  icons = [],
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
    for (const r of found.values()) if (r.ref && r.nom) out.set(r.ref, r.nom)
    for (const o of tools?.objets ?? []) out.set(o.ref, o.name)
    for (const f of tools?.flux ?? []) out.set(f.ref, f.name)
    out.set(INCOMPLETE_REFERENCE, t('cartoSeqIncompleteRef'))
    return out
  }, [references, found, tools, t])
  // La saisie en cours des champs multilignes (voir `valuesOf`) ; l'inspecteur est recréé à
  // chaque élément sélectionné (`key`), la saisie ne passe donc pas d'un élément à l'autre.
  const [drafts, setDrafts] = useState<Values>({})
  const values = valuesOf(item, found, drafts)
  const participantChoice = enumOf(
    participants.map((p) => p.id),
    (id) => participants.find((p) => p.id === id)?.label || id,
  )
  const properties: Record<string, Schema> = { id: { type: 'string' } }
  let required: string[] = []
  if (item.kind === 'participant') {
    properties.label = MULTILINE
    properties.type = enumOf(['participant', 'actor'], (v) => t(`cartoSeqParticipantType_${v}`))
    properties.objet = refChoice(
      t,
      refOf(values.objet),
      (tools?.objets ?? []).map((o) => ({ ref: o.ref, label: o.name, group: o.type_label })),
      names,
      t('cartoSeqNoObject'),
    )
    required = ['type']
  } else if (item.kind === 'message') {
    properties.from = participantChoice
    properties.to = participantChoice
    properties.label = MULTILINE
    properties.arrow = enumOf(SEQUENCE_ARROWS, (v) => t(`cartoSeqArrow_${v.replace(/-/g, '_')}`))
    // Ticket 6604f68c : le lien d'un participant est dans `extend.reference` (ticket
    // 481c0dc1) ; l'ancienne clé `objet` n'arrive plus à l'éditeur (convertie à l'ouverture)
    // et ne doit pas être relue « au cas où ». L'objet est celui trouvé par le serveur.
    const objectOf = (id: unknown) => {
      const reference = asReference(participants.find((p) => p.id === id)?.extend?.reference)
      return reference ? targetOf(reference, found) : undefined
    }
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
    properties.text = MULTILINE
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
      setDrafts({ label: next.label, text: next.text })
      const patch = patchOf(
        item,
        valuesOf(item, found),
        next,
        (ref) => referenceFrom(ref, tools, found),
        (ref) => tools?.objets.find((o) => o.ref === ref)?.sequence_icon,
      )
      if (patch) onApply(item.id, patch)
    },
    [item, found, tools, onApply],
  )
  const linked = (value: unknown) => {
    const ref = refOf(value)
    return ref === INCOMPLETE_REFERENCE ? undefined : ref
  }
  const objet = item.kind === 'participant' ? linked(values.objet) : undefined
  const flux = item.kind === 'message' ? linked(values.flux) : undefined
  // Le titre montre les lignes, pas les balises (`pre-line` les rend).
  const title = titleOf(t, item)
  const description = descriptionOf(item)
  const canBranch = item.kind === 'block' && ['alt', 'par', 'critical'].includes(item.type)
  return (
    <section className="stack pg-inspector-panel" aria-label={t('cartoSeqProps', { id: item.id })}>
      <div className="pg-head">
        <h3 className="pg-head-title" style={{ whiteSpace: 'pre-line' }}>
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
      {item.kind === 'participant' ? (
        <ParticipantIcon
          value={iconOf(item.extend)}
          icons={icons}
          readOnly={readOnly}
          onChange={(name) => onApply(item.id, { extend: { icon: name === '' ? null : name } })}
        />
      ) : null}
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

/** L'icône d'un participant : un choix parmi le catalogue, ou « Aucune ». Un nom écrit qui
 *  n'est pas au catalogue reste dans l'annexe tant qu'on n'en choisit pas un autre ; il est
 *  montré comme inconnu (le composant dessine alors la boîte ordinaire). */
function ParticipantIcon({
  value,
  icons,
  readOnly,
  onChange,
}: {
  value: string
  icons: IconChoice[]
  readOnly: boolean
  onChange: (name: string) => void
}) {
  const { t } = useTranslation()
  const unknown = value !== '' && !icons.some((icon) => icon.name === value)
  return (
    <section className="stack-tight carto-seq-icon" aria-label={t('cartoSeqIcon')}>
      <h4 className="carto-dmn-tool-group-title">{t('cartoSeqIcon')}</h4>
      <SequenceIconChoices value={value} icons={icons} onChange={onChange} readOnly={readOnly} label={t('cartoSeqIcon')} compact />
      {unknown ? <p className="muted small">{t('cartoSeqIconUnknown', { name: value })}</p> : null}
    </section>
  )
}

/** Le titre du panneau : ce que l'élément affiche dans le dessin. */
function titleOf(t: TFunction, item: SequenceItem): string {
  switch (item.kind) {
    case 'participant':
      return brToLines(item.label) || item.id
    case 'message':
      return brToLines(item.label) || t('cartoSeqKind_message')
    case 'note':
      return brToLines(item.text) || t('cartoSeqKind_note')
    case 'block':
      return item.branches[0]?.label ? `${t(`cartoSeqBlock_${item.type}`)} · ${item.branches[0].label}` : t(`cartoSeqBlock_${item.type}`)
  }
}
