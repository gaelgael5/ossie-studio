import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoSequenceObjectTool } from '../apiClient'
import { asciiLower } from '../slug'
import { ArchimateIcon } from './ArchimateIcon'
import { SEQUENCE_BLOCKS } from './urbanSequence'
import type { SequenceBlockType, SequenceItem, SequenceParticipant } from './urbanSequence'

// La boîte à outils d'une séquence (epic « Cartographie — diagrammes de séquence ») : celle
// du composant urban-sequence est masquée, Ossie affiche la sienne à côté de l'éditeur.
// - « Ajouter » : un participant ou un acteur libre, un message entre deux participants
//   (choisis ici, ou proposés par la sélection du dessin), une note ;
// - « Encadrer la sélection » : les blocs (si / sinon, optionnel, boucle, parallèle,
//   critique, interruption, zone) autour des messages et notes sélectionnés ;
// - « Objets de la cartographie » : tous les objets de l'espace (Gael : « en attendant on
//   voit tout dans la boîte à outils »), avec une recherche ; un clic ajoute un participant
//   qui représente l'objet.

interface Props {
  objects: CartoSequenceObjectTool[]
  participants: SequenceParticipant[]
  selection: SequenceItem[]
  /** Les objets déjà représentés par un participant (`type/CLÉ`). */
  placed: Set<string>
  disabled?: boolean
  onAddObject: (tool: CartoSequenceObjectTool) => void
  onAddParticipant: (type: 'participant' | 'actor') => void
  onAddMessage: (from: string, to: string) => void
  onAddNote: () => void
  onWrap: (type: SequenceBlockType) => void
}

export function SequenceToolbox({
  objects,
  participants,
  selection,
  placed,
  disabled = false,
  onAddObject,
  onAddParticipant,
  onAddMessage,
  onAddNote,
  onWrap,
}: Props) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  // Les participants sélectionnés dans le dessin proposent l'émetteur et le destinataire.
  const picked = selection.filter((i) => i.kind === 'participant').map((i) => i.id)
  const pickedKey = picked.join('\u0000')
  useEffect(() => {
    const [first, second] = pickedKey ? pickedKey.split('\u0000') : []
    if (first) setFrom(first)
    if (second) setTo(second)
  }, [pickedKey])
  const ids = participants.map((p) => p.id)
  const fromValue = ids.includes(from) ? from : (ids[0] ?? '')
  const toValue = ids.includes(to) ? to : (ids.find((id) => id !== fromValue) ?? fromValue)
  const wrappable = selection.some((i) => i.kind !== 'participant')
  const needle = asciiLower(search.trim())
  const shown = objects.filter((o) => !needle || asciiLower(`${o.name} ${o.key} ${o.type_label}`).includes(needle))
  const nameOf = (id: string) => participants.find((p) => p.id === id)?.label || id
  return (
    <aside className="panel carto-dmn-toolbox carto-seq-toolbox" aria-label={t('cartoSeqToolbox')}>
      <h2 className="carto-detail-title">{t('cartoSeqToolbox')}</h2>
      <section className="stack-tight" aria-label={t('cartoSeqToolsAdd')}>
        <h3 className="carto-dmn-tool-group-title">{t('cartoSeqToolsAdd')}</h3>
        <div className="carto-seq-tool-actions">
          <button type="button" className="btn btn-sm" disabled={disabled} onClick={() => onAddParticipant('participant')}>
            {t('cartoSeqToolParticipant')}
          </button>
          <button type="button" className="btn btn-sm" disabled={disabled} onClick={() => onAddParticipant('actor')}>
            {t('cartoSeqToolActor')}
          </button>
        </div>
        <div className="carto-seq-message">
          <select
            className="select"
            aria-label={t('cartoSeqMessageFrom')}
            value={fromValue}
            disabled={disabled || ids.length === 0}
            onChange={(e) => setFrom(e.target.value)}
          >
            {participants.map((p) => (
              <option key={p.id} value={p.id}>
                {nameOf(p.id)}
              </option>
            ))}
          </select>
          <select
            className="select"
            aria-label={t('cartoSeqMessageTo')}
            value={toValue}
            disabled={disabled || ids.length === 0}
            onChange={(e) => setTo(e.target.value)}
          >
            {participants.map((p) => (
              <option key={p.id} value={p.id}>
                {nameOf(p.id)}
              </option>
            ))}
          </select>
        </div>
        <div className="carto-seq-tool-actions">
          <button
            type="button"
            className="btn btn-sm"
            disabled={disabled || ids.length === 0}
            title={ids.length === 0 ? t('cartoSeqNoParticipant') : undefined}
            onClick={() => onAddMessage(fromValue, toValue)}
          >
            {t('cartoSeqToolMessage')}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={disabled || ids.length === 0}
            title={ids.length === 0 ? t('cartoSeqNoParticipant') : undefined}
            onClick={onAddNote}
          >
            {t('cartoSeqToolNote')}
          </button>
        </div>
      </section>
      <section className="stack-tight" aria-label={t('cartoSeqToolsBlocks')}>
        <h3 className="carto-dmn-tool-group-title">{t('cartoSeqToolsBlocks')}</h3>
        {!wrappable ? <p className="muted small">{t('cartoSeqBlocksHint')}</p> : null}
        <div className="carto-seq-tool-actions">
          {SEQUENCE_BLOCKS.map((type) => (
            <button
              key={type}
              type="button"
              className="btn btn-sm"
              disabled={disabled || !wrappable}
              onClick={() => onWrap(type)}
            >
              {t(`cartoSeqBlock_${type}`)}
            </button>
          ))}
        </div>
      </section>
      <section className="stack-tight" aria-label={t('cartoSeqToolsObjects')}>
        <h3 className="carto-dmn-tool-group-title">{t('cartoSeqToolsObjects')}</h3>
        <p className="muted small">{t('cartoSeqObjectsHint')}</p>
        <input
          className="input"
          type="search"
          aria-label={t('cartoSeqObjectsSearch')}
          placeholder={t('cartoSeqObjectsSearch')}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {shown.length === 0 ? <p className="muted small">{t('cartoSeqObjectsEmpty')}</p> : null}
        <ul className="carto-dmn-tools">
          {shown.map((tool) => (
            <li key={tool.ref}>
              <button
                type="button"
                className="carto-dmn-tool"
                disabled={disabled}
                aria-label={t('cartoSeqAddObject', { name: tool.name })}
                onClick={() => onAddObject(tool)}
              >
                {tool.icon ? <ArchimateIcon svg={tool.icon} /> : null}
                <span className="carto-dmn-tool-text">
                  <span className="carto-dmn-tool-name">{tool.name}</span>
                  <span className="muted small">{`${tool.key} · ${tool.type_label}`}</span>
                  {placed.has(tool.ref) ? <span className="carto-dmn-tool-element">{t('cartoSeqPlaced')}</span> : null}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </aside>
  )
}
