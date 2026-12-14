import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { PastedSequence, SequenceFormat } from './sequenceFormat'

// Le mode « Coller » de l'import d'une séquence (ticket 03a34bd2) : la zone où l'on colle,
// la lecture du presse-papiers et le format détecté, que la personne peut corriger. Le
// texte suit ensuite le chemin d'un fichier (`ImportSequenceDialog`).

const FORMAT_LABELS: Record<SequenceFormat, string> = {
  mermaid: 'cartoImportPasteMermaid',
  plantuml: 'cartoImportPastePlantUml',
}

export function SequencePaste({
  text,
  onText,
  detected,
  format,
  onFormat,
}: {
  text: string
  onText: (text: string) => void
  detected: PastedSequence
  /** Le format retenu : celui choisi par la personne, sinon celui détecté. */
  format: SequenceFormat | null
  onFormat: (format: SequenceFormat) => void
}) {
  const { t } = useTranslation()
  const [refused, setRefused] = useState(false)
  const readClipboard = async () => {
    setRefused(false)
    // Hors HTTPS, `navigator.clipboard` n'existe pas (l'appel lève) ; ailleurs, la lecture
    // peut être refusée par la personne ou par le navigateur (Firefox). Dans les deux cas,
    // coller au clavier dans la zone reste possible : un message, pas une erreur.
    try {
      onText(await navigator.clipboard.readText())
    } catch {
      setRefused(true)
    }
  }
  return (
    <div className="stack-tight">
      <div className="field">
        <label className="field-label" htmlFor="carto-sequence-paste">
          {t('cartoImportPasteArea')}
        </label>
        <textarea
          id="carto-sequence-paste"
          className="textarea mono"
          rows={8}
          value={text}
          placeholder={t('cartoImportPastePlaceholder')}
          onChange={(e) => onText(e.target.value)}
        />
      </div>
      <div className="row">
        <button type="button" className="btn" onClick={() => void readClipboard()}>
          {t('cartoImportPasteClipboard')}
        </button>
      </div>
      {refused ? (
        <p className="info-note" role="status">
          {t('cartoImportPasteClipboardRefused')}
        </p>
      ) : null}
      {detected.kind === 'empty' ? null : (
        <div className="field">
          <label className="field-label" htmlFor="carto-sequence-paste-format">
            {t('cartoImportPasteFormat')}
          </label>
          <select
            id="carto-sequence-paste-format"
            className="select"
            value={format ?? ''}
            onChange={(e) => onFormat(e.target.value as SequenceFormat)}
          >
            {format ? null : <option value="">{t('cartoImportPasteFormatNone')}</option>}
            {(['mermaid', 'plantuml'] as const).map((f) => (
              <option key={f} value={f}>
                {t(FORMAT_LABELS[f])}
              </option>
            ))}
          </select>
          {detected.kind === 'sequence' ? (
            <span className="field-hint">
              {t(detected.fenced ? 'cartoImportPasteDetectedFenced' : 'cartoImportPasteDetected', {
                format: t(FORMAT_LABELS[detected.format]),
              })}
            </span>
          ) : format ? null : (
            <span className="field-error">{t('cartoImportPasteRefused')}</span>
          )}
        </div>
      )}
    </div>
  )
}
