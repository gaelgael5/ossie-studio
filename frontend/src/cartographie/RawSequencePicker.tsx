import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { IndexedRawDiagram } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { diagramName } from '../pages/RawDiagramPage'
import { asciiLower } from '../slug'
import { Dialog } from './DialogParts'

// Fenêtre de sélection de l'import « depuis raw » d'une séquence (ticket 4ddec033) : les
// diagrammes de séquence collectés dans raw (genre `sequence`, Mermaid ou PlantUML, lus
// dans l'index des documents par `/raw-explorer/diagrams`, ticket ee2949c2), avec leur
// titre, leur source, leur chemin, leur format et leur nombre de participants ; une
// recherche sur le titre, le chemin ou un nom de participant, un filtre par source. Le
// diagramme choisi repart dans la fenêtre d'import, qui le traite comme un fichier.

/** Le nom d'un format de diagramme (nom propre, non traduit). */
export const DIAGRAM_FORMATS: Record<IndexedRawDiagram['format'], string> = { plantuml: 'PlantUML', mermaid: 'Mermaid' }

/** Le nom d'un diagramme de raw : son titre, sinon son fichier d'origine (et son rang). */
export function rawDiagramLabel(d: Pick<IndexedRawDiagram, 'title' | 'origin' | 'block'>): string {
  return d.title || diagramName(d)
}

/** Le nom proposé pour la séquence importée d'un diagramme de raw (Gael, 19/12/2026) : son
 *  titre, sinon le nom de son fichier sans extension, les tirets changés en espaces
 *  (`admin-ouvrir-caisse.puml` → `admin ouvrir caisse`), avec son rang quand le fichier en
 *  porte plusieurs. */
export function proposedSequenceName(d: Pick<IndexedRawDiagram, 'title' | 'origin' | 'block'>): string {
  if (d.title) return d.title
  const file = d.origin.split('/').pop() ?? d.origin
  const base = file.replace(/\.[^.]+$/, '') || file
  const name = base.replace(/-+/g, ' ').replace(/\s+/g, ' ').trim() || base
  return d.block > 1 || /\.(md|markdown)$/i.test(file) ? `${name} #${d.block}` : name
}

/** Le chemin montré d'un diagramme : son fichier d'origine dans le dépôt, avec son rang
 *  quand le fichier en porte plusieurs (`docs/flux.puml #2`). */
export function rawDiagramPath(d: Pick<IndexedRawDiagram, 'origin' | 'block'>): string {
  return d.block > 1 ? `${d.origin} #${d.block}` : d.origin
}

function matches(d: IndexedRawDiagram, needle: string): boolean {
  if (!needle) return true
  return asciiLower([d.title, d.origin, d.path, ...d.participants].join('\n')).includes(needle)
}

export function RawSequencePicker({
  spaceId,
  branchId,
  onPick,
  onFile,
  onClose,
}: {
  spaceId: string
  branchId: string
  onPick: (diagram: IndexedRawDiagram) => void
  /** Aucun diagramme de séquence dans raw : revenir à l'import d'un fichier. */
  onFile: () => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [source, setSource] = useState('')
  const listed = useQuery({
    queryKey: ['raw-sequence-diagrams', spaceId, branchId],
    queryFn: () => api.searchRawDiagrams(spaceId, branchId, { kind: 'sequence' }),
    staleTime: 30_000,
    retry: false,
  })
  // Le serveur filtre déjà le genre ; un autre genre n'est jamais proposé.
  const all = (listed.data?.diagrams ?? []).filter((d) => d.kind === 'sequence')
  const sources = [...new Set(all.map((d) => d.source))].sort()
  const needle = asciiLower(search.trim())
  const shown = all.filter((d) => (!source || d.source === source) && matches(d, needle))
  const truncated = listed.data !== undefined && listed.data.total > listed.data.diagrams.length
  return (
    <Dialog title={t('cartoRawSequenceTitle')} onClose={onClose}>
      <ErrorList messages={listed.error ? errorMessages(t, listed.error) : []} />
      {listed.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {listed.data && all.length === 0 ? (
        <div className="stack" role="status">
          <p className="empty-note">{t('cartoRawSequenceNone')}</p>
          <div className="row">
            <button type="button" className="btn btn-primary" onClick={onFile}>
              {t('cartoRawSequenceUseFile')}
            </button>
          </div>
        </div>
      ) : null}
      {all.length > 0 ? (
        <>
          <div className="row carto-raw-pick-filters">
            <input
              type="search"
              className="input"
              aria-label={t('cartoRawSequenceSearch')}
              placeholder={t('cartoRawSequenceSearch')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {sources.length > 1 ? (
              <select
                className="select"
                aria-label={t('cartoRawSequenceSource')}
                value={source}
                onChange={(e) => setSource(e.target.value)}
              >
                <option value="">{t('cartoRawSequenceAllSources')}</option>
                {sources.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            ) : null}
          </div>
          <span className="muted small">
            {truncated
              ? t('cartoRawSequenceTruncated', { shown: listed.data?.diagrams.length, total: listed.data?.total })
              : t('cartoRawSequenceCount', { count: all.length })}
          </span>
          {shown.length === 0 ? (
            <p className="muted small">{t('cartoRawSequenceNoMatch')}</p>
          ) : (
            <ul className="carto-pick-list carto-raw-pick-list" role="listbox" aria-label={t('cartoRawSequenceTitle')}>
              {shown.map((d) => (
                <li key={`${d.source}/${d.path}`}>
                  <button type="button" role="option" aria-selected={false} className="carto-pick" onClick={() => onPick(d)}>
                    <span className="stack-tight">
                      <strong>{rawDiagramLabel(d)}</strong>
                      <span className="mono muted small">{`${d.source} / ${rawDiagramPath(d)}`}</span>
                    </span>
                    <span className="carto-chips">
                      <span className="carto-prop-chip">{DIAGRAM_FORMATS[d.format] ?? d.format}</span>
                      <span className="carto-prop-chip">
                        {t('cartoSequenceParticipantsCount', { count: d.participants.length })}
                      </span>
                      {d.error ? <span className="badge badge-warn">{t('cartoRawSequenceMalformed')}</span> : null}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : null}
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {t('cancelEdit')}
        </button>
      </div>
    </Dialog>
  )
}
