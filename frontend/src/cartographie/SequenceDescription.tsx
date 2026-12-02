import { Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { useTranslation } from 'react-i18next'
import { lazyChunk } from '../lazyChunk'
import type { SequenceTextEditor } from './urbanSequence'

// La description Markdown d'un élément d'une séquence (`items.<id>.description` de
// l'annexe) se rédige avec l'éditeur visuel du dépôt (BlockNote, celui des descriptions
// de la Curation et des fiches d'objet), chargé à la demande. Le panneau de propriétés
// d'Ossie le monte directement ; le délégué `textEditor` du composant urban-sequence
// monte le même éditeur dans le conteneur que le composant lui donne, et rend de quoi le
// démonter.

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

export function SequenceDescriptionEditor({
  itemId,
  value,
  onChange,
}: {
  itemId: string
  /** Lu à l'ouverture seulement : l'éditeur garde ensuite sa saisie. */
  value: string
  onChange: (markdown: string) => void
}) {
  const { t } = useTranslation()
  return (
    <Suspense fallback={<p className="muted small">{t('loading')}</p>}>
      <MarkdownEditor
        initial={value}
        label={t('cartoSeqDescriptionOf', { id: itemId })}
        onReady={() => undefined}
        onChange={onChange}
      />
    </Suspense>
  )
}

/** Le délégué `textEditor` d'urban-sequence : BlockNote monté dans `container`. */
export const blockNoteTextEditor: SequenceTextEditor = (container, { value, onChange, item }) => {
  // Un hôte à soi dans le conteneur : le composant vide le conteneur juste après le
  // démontage, l'arbre React reste rattaché à son hôte jusqu'à son démontage.
  const host = document.createElement('div')
  host.className = 'carto-seq-description-editor'
  container.append(host)
  const root = createRoot(host)
  root.render(<SequenceDescriptionEditor itemId={item.id} value={value} onChange={onChange} />)
  return () => {
    host.remove()
    // Le composant démonte pendant son propre rendu : React ne démonte pas une racine
    // de façon synchrone au milieu d'un autre rendu.
    window.setTimeout(() => root.unmount(), 0)
  }
}
