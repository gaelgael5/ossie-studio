import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { DiagramExport } from '../apiClient'
import { errorMessages } from '../errors'
import { CodeViewer } from '../components/CodeViewer'
import { CopyButton } from '../components/CopyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { downloadBlob, downloadText } from '../components/downloadText'
import { hostDefault } from './exportOffers'
import type { ExportOffers, ExportProducer, OfferGenre } from './exportOffers'
import type { ExportOptionSpec, ExportOptionValue } from './urbanExport'

// Fenêtre « Exporter » d'un diagramme (epic fcb186f5, ticket db06b8e6). Gael, 04/12/2026 :
// « le déclenchement se fait sur le bouton … ; ça affiche une fenêtre pour identifier le type
// d'export, le choix du format, et la version ». Type = genre de diagramme dans le format,
// version = version de la syntaxe ; sortie : télécharger ou copier.
//
// Les choix proposés (`loadFormats`) sont l'union de ce que le composant annonce et de ce
// qu'Ossie sait produire (ticket 13c856d1, `exportOffers`). Un triplet produit par le composant
// montre ses options (marge, fond, densité…), décrites par le composant ; un contenu binaire
// (PNG) se télécharge et se montre en image, sans texte ni « copier ».

export interface ExportChoice {
  format: string
  /** Pour le composant : son genre ; pour Ossie : le nom qu'Ossie lui donne. */
  genre: string
  version: string
  /** Vue d'un modèle ; vide : la première. */
  view: string
  /** Qui produit ce triplet : le composant, ou Ossie (repli). */
  by: ExportProducer
  /** Valeurs des options du format (export produit par le composant). */
  options: Record<string, ExportOptionValue>
}

/** Délai avant de relancer l'export après une frappe dans une option (nombre, texte). */
const OPTION_DELAY_MS = 400
/** Au-delà, les avertissements du composant sont résumés. */
const WARNING_LINES = 6

/** Le libellé d'un genre : celui d'Ossie quand il connaît ce genre, sinon sa traduction pour
 * ce composant, sinon le libellé du composant. */
function genreLabel(t: TFunction, component: string, genre: OfferGenre): string {
  const fallback = genre.label ?? genre.id
  return genre.named
    ? t(`exportGenre_${genre.named}`, { defaultValue: fallback })
    : t(`exportGenreOf_${component}_${genre.id}`, { defaultValue: fallback })
}

/** Une ligne par avertissement du composant : traduit par son code quand Ossie le connaît,
 * sinon le message du composant ; sans répétition. */
function warningLines(t: TFunction, warnings: { code: string; message: string }[]): string[] {
  const lines = new Set<string>()
  for (const w of warnings) lines.add(t(`exportWarning_${w.code}`, { defaultValue: w.message }))
  const all = Array.from(lines)
  return all.length > WARNING_LINES
    ? [...all.slice(0, WARNING_LINES), t('exportWarningsMore', { count: all.length - WARNING_LINES })]
    : all
}

/** L'adresse d'une image binaire, le temps de l'afficher. */
function useImageUrl(bytes: Uint8Array | undefined, type: string): string | null {
  const [url, setUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!bytes) {
      setUrl(null)
      return undefined
    }
    const made = URL.createObjectURL(new Blob([bytes as BlobPart], { type }))
    setUrl(made)
    return () => URL.revokeObjectURL(made)
  }, [bytes, type])
  return url
}

/** Une option d'un format, présentée d'après sa description par le composant. Une case ou
 * une liste s'applique aussitôt ; un nombre ou un texte, une fois la frappe posée. */
function OptionField({
  spec,
  value,
  onChange,
}: {
  spec: ExportOptionSpec
  value: ExportOptionValue
  onChange: (value: ExportOptionValue) => void
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState(String(value))
  const typed = spec.type === 'number' || spec.type === 'string'
  useEffect(() => {
    if (!typed || draft === String(value)) return undefined
    // Un nombre illisible (champ vidé) n'est pas envoyé : la dernière valeur reste.
    if (spec.type === 'number' && (draft.trim() === '' || Number.isNaN(Number(draft)))) return undefined
    const timer = window.setTimeout(() => onChange(spec.type === 'number' ? Number(draft) : draft), OPTION_DELAY_MS)
    return () => window.clearTimeout(timer)
    // `onChange` change à chaque rendu : seul le texte tapé relance le délai.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft])
  const label = t(`exportOption_${spec.id}`, { defaultValue: spec.label || spec.id })
  if (spec.type === 'boolean') {
    return (
      <label className="check">
        <input type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />
        {label}
      </label>
    )
  }
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {spec.type === 'enum' ? (
        <select className="select" value={String(value)} onChange={(e) => onChange(e.target.value)}>
          {(spec.values ?? []).map((v) => (
            <option key={v.id} value={v.id}>
              {t(`exportOptionValue_${spec.id}_${v.id}`, { defaultValue: v.label || v.id })}
            </option>
          ))}
        </select>
      ) : spec.type === 'number' ? (
        <input
          className="input"
          type="number"
          min={spec.min}
          max={spec.max}
          step="any"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
      ) : (
        <input className="input" type="text" value={draft} onChange={(e) => setDraft(e.target.value)} />
      )}
    </label>
  )
}

/** Le compte des ouvertures de la fenêtre d'export (ticket f4422779). */
let openings = 0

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
  loadFormats: () => Promise<ExportOffers>
  loadExport: (choice: ExportChoice) => Promise<DiagramExport>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [opening] = useState(() => (openings += 1))
  // Les exports de cette ouverture (une image peut peser lourd) ne servent plus après elle.
  useEffect(
    () => () => queryClient.removeQueries({ queryKey: ['diagram-export', ...queryKey, opening] }),
    // `queryKey` est recréé à chaque rendu par l'appelant : seule la fermeture compte.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [queryClient, opening],
  )
  const formats = useQuery({ queryKey: ['diagram-export-formats', ...queryKey.slice(0, 1)], queryFn: loadFormats })
  const [picked, setPicked] = useState<Partial<Pick<ExportChoice, 'format' | 'genre' | 'version' | 'view'>>>({})
  // Valeurs d'options choisies, par format : revenir à un format retrouve ses réglages.
  const [tuned, setTuned] = useState<Record<string, Record<string, ExportOptionValue>>>({})
  const [pixels, setPixels] = useState<{ width: number; height: number } | null>(null)
  const offers = formats.data?.formats ?? []
  const offer = offers.find((f) => f.id === picked.format) ?? offers[0]
  const genre = offer?.genres.find((g) => g.id === picked.genre) ?? offer?.genres[0]
  const version = genre?.versions.find((v) => v.id === picked.version) ?? genre?.versions[0]
  const by: ExportProducer = version?.by ?? 'ossie'
  // Les options sont celles du composant : elles ne valent que pour ce qu'il produit.
  const specs = by === 'component' ? (offer?.options ?? []) : []
  const format = offer?.id ?? ''
  const options = Object.fromEntries(specs.map((s) => [s.id, tuned[format]?.[s.id] ?? hostDefault(s)]))
  const choice: ExportChoice = {
    format,
    genre: (by === 'component' ? genre?.id : (genre?.ossie ?? genre?.id)) ?? '',
    version: version?.id ?? '',
    view: picked.view ?? '',
    by,
    options,
  }
  const exported = useQuery({
    // Ticket f4422779 : `opening` rend le cache propre à cette ouverture de la fenêtre. Sans
    // lui, un export d'avant le dernier enregistrement était remontré à la réouverture,
    // téléchargeable, le temps du recalcul. Dans une même ouverture, revenir à un choix
    // retrouve son résultat (le document enregistré n'a pas changé entre-temps).
    queryKey: ['diagram-export', ...queryKey, opening, choice],
    queryFn: () => loadExport(choice),
    enabled: Boolean(version),
    // Le refus d'un composant (option hors bornes, vue inconnue…) est le même à chaque
    // essai : on le dit tout de suite, sans relancer. Le serveur garde ses nouveaux essais.
    ...(by === 'component' ? { retry: false } : {}),
  })
  const data = exported.data
  const produced = data?.component
  const skipped = Object.entries(data?.skipped ?? {}).filter(([, n]) => n > 0)
  const counted = Object.entries(produced?.exported ?? {}).filter(([, n]) => n > 0)
  // Le document vide est déjà dit par le résumé.
  const warnings = warningLines(t, (produced?.warnings ?? []).filter((w) => w.code !== 'EXPORT_EMPTY'))
  const mediaType = produced?.mediaType ?? ''
  const binaryUrl = useImageUrl(mediaType.startsWith('image/') ? produced?.bytes : undefined, mediaType)
  const isSvg = produced ? mediaType === 'image/svg+xml' : Boolean(data?.filename.endsWith('.svg'))
  const preview =
    binaryUrl ?? (data && isSvg && data.text ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(data.text)}` : null)
  const errors = [
    ...(formats.error ? errorMessages(t, formats.error) : []),
    ...(exported.error ? errorMessages(t, exported.error) : []),
  ]
  // Rien à proposer (décision dont le composant ne suit pas le standard) : pas de listes vides.
  const none = Boolean(formats.data) && offers.length === 0
  const set = (patch: typeof picked) => setPicked((prev) => ({ ...prev, ...patch }))
  // Un nombre de choses, avec son nom : traduit quand Ossie connaît la catégorie du composant.
  const count = (prefix: string, what: string, n: number) =>
    t(`${prefix}_${what}`, { count: n, defaultValue: t('exportCountedOther', { count: n, what }) })
  const download = () => {
    if (!data) return
    if (produced?.bytes) downloadBlob(data.filename, new Blob([produced.bytes as BlobPart], { type: mediaType }))
    else if (produced) downloadText(data.filename, data.text, `${mediaType};charset=utf-8`)
    else downloadText(data.filename, data.text)
  }

  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <div className="panel dialog-panel stack diagram-export">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={errors} />
        {none ? <p className="muted">{t('exportNoFormat')}</p> : null}
        {none ? null : (
          <div className="form-grid">
            <label className="field">
              <span className="field-label">{t('exportFormat')}</span>
              <select className="select" value={format} onChange={(e) => set({ format: e.target.value, genre: '', version: '' })}>
                {offers.map((f) => (
                  <option key={f.id} value={f.id}>
                    {t(`exportFormat_${f.id}`, { defaultValue: f.label ?? f.id })}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span className="field-label">{t('exportGenre')}</span>
              <select className="select" value={genre?.id ?? ''} onChange={(e) => set({ genre: e.target.value })}>
                {(offer?.genres ?? []).map((g) => (
                  <option key={g.id} value={g.id}>
                    {genreLabel(t, formats.data?.component ?? '', g)}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span className="field-label">{t('exportVersion')}</span>
              <select className="select" value={choice.version} onChange={(e) => set({ version: e.target.value })}>
                {(genre?.versions ?? []).map((v) => (
                  <option key={v.id} value={v.id}>
                    {t(`exportVersion_${format}`, { version: v.id, defaultValue: v.label ?? v.id })}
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
            {specs.map((spec) => (
              <OptionField
                key={`${format}:${spec.id}`}
                spec={spec}
                value={options[spec.id]}
                onChange={(value) => setTuned((prev) => ({ ...prev, [format]: { ...prev[format], [spec.id]: value } }))}
              />
            ))}
          </div>
        )}
        {exported.isFetching && !data ? <p className="muted">{t('exportLoading')}</p> : null}
        {data ? (
          <>
            <p className="muted small" role="status">
              {produced
                ? counted.length === 0
                  ? t('exportEmptyDiagram')
                  : t('exportCounted', { list: counted.map(([what, n]) => count('exportCounted', what, n)).join(', ') })
                : data.nodes === 0
                  ? t('exportEmptyView')
                  : t('exportSummary', { nodes: data.nodes, connections: data.connections })}
              {skipped.length > 0
                ? ` ${t('exportSkipped', { list: skipped.map(([what, n]) => count('exportSkipped', what, n)).join(', ') })}`
                : ''}
            </p>
            {warnings.length > 0 ? (
              <ul className="muted small diagram-export-warnings">
                {warnings.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            ) : null}
            {/* Un dessin (SVG, ticket aa46a2bf ; PNG, ticket 13c856d1) se montre tel qu'il sera ouvert. */}
            {preview ? (
              <img
                className="diagram-export-preview"
                alt={t('exportPreview')}
                src={preview}
                onLoad={(e) => setPixels({ width: e.currentTarget.naturalWidth, height: e.currentTarget.naturalHeight })}
              />
            ) : null}
            {/* Les dimensions d'une image en points : ce que change la densité. */}
            {binaryUrl && pixels ? <p className="muted small">{t('exportPixels', pixels)}</p> : null}
            {produced?.bytes ? null : <CodeViewer value={data.text} label={data.filename} maxHeight={360} />}
            <div className="row">
              <button type="button" className="btn btn-primary" onClick={download}>
                {t('exportDownload', { file: data.filename })}
              </button>
              {produced?.bytes ? null : <CopyButton text={data.text} />}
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
