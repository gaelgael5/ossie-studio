import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { PickedFile } from './ContractDropZone'

// Coller le contenu d'un contrat plutôt que choisir un fichier (Gael, 08/12/2026 : « dans
// l'import de contrat, pouvoir copier-coller le payload directement »). Le texte collé
// suit le même chemin qu'un fichier : il reçoit un nom d'après son contenu (le serveur
// reconnaît le format par l'extension et le contenu), puis il est analysé par l'appelant.

/** Un nom de fichier pour un contenu collé : JSON, WSDL, SDL GraphQL, sinon YAML. */
export function pastedName(text: string): string {
  const head = text.trimStart()
  if (head.startsWith('{') || head.startsWith('[')) return 'contrat.json'
  if (head.startsWith('<')) return 'contrat.wsdl'
  if (/^(openapi|swagger|asyncapi)\s*:/m.test(text)) return 'contrat.yaml'
  if (/^\s*(schema|type|input|enum|interface|union|scalar|directive|extend)\b[^:\n]*[{=@]/m.test(text)) return 'contrat.graphql'
  return 'contrat.yaml'
}

export function ContractPaste({ onFile }: { onFile: (file: PickedFile) => void }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  if (!open) {
    return (
      <button type="button" className="btn-link contract-paste-toggle" onClick={() => setOpen(true)}>
        {t('contratPasteOpen')}
      </button>
    )
  }
  return (
    <div className="stack stack-tight">
      <label className="field">
        <span>{t('contratPasteLabel')}</span>
        <textarea
          className="input mono contract-paste"
          rows={10}
          spellCheck={false}
          aria-label={t('contratPasteLabel')}
          placeholder={t('contratPastePlaceholder')}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <div className="row">
        <button
          type="button"
          className="btn btn-sm"
          disabled={!text.trim()}
          onClick={() => onFile({ name: pastedName(text), content: text })}
        >
          {t('contratPasteAnalyze')}
        </button>
        <button type="button" className="btn btn-sm" onClick={() => setOpen(false)}>
          {t('cancelEdit')}
        </button>
      </div>
    </div>
  )
}
