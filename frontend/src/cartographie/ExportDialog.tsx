import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { DiagramExport, DiagramExportFormats } from '../apiClient'
import { errorMessages } from '../errors'
import { CodeViewer } from '../components/CodeViewer'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { downloadText } from '../components/downloadText'

// Fenêtre « Exporter » d'un diagramme (epic fcb186f5, ticket db06b8e6). Gael, 04/12/2026 :
// « le déclenchement se fait sur le bouton … ; ça affiche une fenêtre pour identifier le type
// d'export, le choix du format, et la version ». Type = genre de diagramme dans le format,
// version = version de la syntaxe ; sortie : télécharger ou copier. Les choix proposés
// viennent du serveur (`formats`) : PlantUML et SVG s'y ajouteront sans changer la fenêtre.
// Faite pour les modèles d'abord, puis les séquences et le BPMN.

export interface ExportChoice {
  format: string
  genre: string
  version: string
  /** Vue d'un modèle ; vide : la première. */
  view: string
}

export function ExportDialog({
  title,
  queryKey,
  loadFormats,
  loadExport,
  onClose,
}: {
  title: string
  /** Clé de cache propre au diagramme exporté. */
  queryKey: unknown[]
  loadFormats: () => Promise<DiagramExportFormats>
  loadExport: (choice: ExportChoice) => Promise<DiagramExport>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const formats = useQuery({ queryKey: ['diagram-export-formats', ...queryKey.slice(0, 1)], queryFn: loadFormats })
  const [picked, setPicked] = useState<Partial<ExportChoice>>({})
  const offers = formats.data?.formats ?? {}
  const format = picked.format ?? Object.keys(offers)[0] ?? ''
  const offer = offers[format]
  const choice: ExportChoice = {
    format,
    genre: picked.genre && offer?.genres.includes(picked.genre) ? picked.genre : (offer?.genres[0] ?? ''),
    version: picked.version && offer?.versions.includes(picked.version) ? picked.version : (offer?.versions[0] ?? ''),
    view: picked.view ?? '',
  }
  const exported = useQuery({
    queryKey: ['diagram-export', ...queryKey, choice],
    queryFn: () => loadExport(choice),
    enabled: Boolean(offer),
  })
  const data = exported.data
  const skipped = Object.entries(data?.skipped ?? {}).filter(([, n]) => n > 0)
  const errors = [
    ...(formats.error ? errorMessages(t, formats.error) : []),
    ...(exported.error ? errorMessages(t, exported.error) : []),
  ]
  const set = (patch: Partial<ExportChoice>) => setPicked((prev) => ({ ...prev, ...patch }))

  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <div className="panel dialog-panel stack diagram-export">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={errors} />
        <div className="form-grid">
          <label className="field">
            <span className="field-label">{t('exportFormat')}</span>
            <select className="select" value={format} onChange={(e) => set({ format: e.target.value, genre: '', version: '' })}>
              {Object.keys(offers).map((f) => (
                <option key={f} value={f}>
                  {t(`exportFormat_${f}`, { defaultValue: f })}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">{t('exportGenre')}</span>
            <select className="select" value={choice.genre} onChange={(e) => set({ genre: e.target.value })}>
              {(offer?.genres ?? []).map((g) => (
                <option key={g} value={g}>
                  {t(`exportGenre_${g}`, { defaultValue: g })}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">{t('exportVersion')}</span>
            <select className="select" value={choice.version} onChange={(e) => set({ version: e.target.value })}>
              {(offer?.versions ?? []).map((v) => (
                <option key={v} value={v}>
                  {t(`exportVersion_${format}`, { version: v, defaultValue: v })}
                </option>
              ))}
            </select>
          </label>
          {data?.views && data.views.length > 1 ? (
            <label className="field">
              <span className="field-label">{t('exportView')}</span>
              <select className="select" value={data.view} onChange={(e) => set({ view: e.target.value })}>
                {data.views.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name || v.id}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        {exported.isFetching && !data ? <p className="muted">{t('exportLoading')}</p> : null}
        {data ? (
          <>
            <p className="muted small" role="status">
              {data.nodes === 0 ? t('exportEmptyView') : t('exportSummary', { nodes: data.nodes, connections: data.connections })}
              {skipped.length > 0
                ? ` ${t('exportSkipped', { list: skipped.map(([what, n]) => t(`exportSkipped_${what}`, { count: n })).join(', ') })}`
                : ''}
            </p>
            {/* Un dessin (SVG, ticket aa46a2bf) se montre aussi tel qu'il sera ouvert. */}
            {data.filename.endsWith('.svg') && data.text ? (
              <img
                className="diagram-export-preview"
                alt={t('exportPreview')}
                src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(data.text)}`}
              />
            ) : null}
            <CodeViewer value={data.text} label={data.filename} maxHeight={360} />
            <div className="row">
              <button type="button" className="btn btn-primary" onClick={() => downloadText(data.filename, data.text)}>
                {t('exportDownload', { file: data.filename })}
              </button>
              <CopyButton text={data.text} />
              <button type="button" className="btn" onClick={onClose}>
                {t('close')}
              </button>
            </div>
          </>
        ) : null}
      </div>
    </div>
  )
}
