import { Suspense, useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from './IconButton'
import type { MarkdownEditorHandle } from './MarkdownEditor'
import { lazyChunk } from '../lazyChunk'

// Un texte long (Markdown) lu ou rédigé dans une fenêtre (ticket ae88ff34, Gael : « quand
// le champ est prévu multiligne, la sélection l'ouvre dans une popup avec le bon composant
// de lecture pour du markdown »). Même éditeur visuel que la documentation d'un objet
// (BlockNote), chargé à la demande ; en lecture seule, il ne fait que lire.
const MarkdownEditor = lazyChunk(() => import('./MarkdownEditor'))

export function MarkdownDialog({
  title,
  initial,
  readOnly,
  onApply,
  onClose,
}: {
  title: string
  initial: string
  readOnly: boolean
  onApply?: (text: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const handle = useRef<MarkdownEditorHandle | null>(null)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel modal-editor">
        <div className="row modal-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <Suspense fallback={<p className="muted">{t('loading')}</p>}>
          <MarkdownEditor
            initial={initial}
            editable={!readOnly}
            label={title}
            fill
            onReady={(h) => {
              handle.current = h
            }}
          />
        </Suspense>
        <div className="row modal-foot">
          {readOnly || !onApply ? (
            <button type="button" className="btn" onClick={onClose}>
              {t('close')}
            </button>
          ) : (
            <>
              <button type="button" className="btn" onClick={onClose}>
                {t('cancelEdit')}
              </button>
              <button type="button" className="btn btn-primary" onClick={() => onApply(handle.current?.getMarkdown() ?? initial)}>
                {t('cartoApply')}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
