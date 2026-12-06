import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DiagramFrame } from '../components/DiagramFrame'
import { ErrorList } from '../components/ErrorList'
import type { DiagramNavigator } from '../diagramNavigator'
import { blockNoteTextEditor } from './SequenceDescription'
import {
  SEQUENCE_CHANGE_EVENT,
  SEQUENCE_SELECT_EVENT,
  SEQUENCE_TAG,
  loadUrbanSequence,
  sequenceNavigator,
} from './urbanSequence'
import type { SequenceElement, SequenceSelectDetail } from './urbanSequence'

// L'éditeur d'une séquence (epic « Cartographie — diagrammes de séquence ») : l'élément
// `<urban-sequence>`, qui reçoit le Mermaid et l'annexe tels qu'ils sont rangés
// (`setSource`). Sa boîte à outils intégrée est masquée (`toolbox="none"`) : Ossie affiche
// la sienne à côté. Sa petite fenêtre de propriétés aussi : chaque sélection est
// interceptée (`preventDefault()` sur `urban-sequence-select`) et remonte à la page, qui
// montre le panneau de propriétés d'Ossie et renvoie les modifications par `apply`. La
// description Markdown d'un élément se rédige avec BlockNote (délégué `textEditor`).
// Son thème suit celui d'Ossie par le raccord `--urban-sequence-*` de styles.css. Sans le
// droit d'écrire, il s'ouvre en lecture seule (`readonly`) : on sélectionne, rien ne se
// modifie.
// Recherche d'un élément (Ctrl/Commande + F) et recadrage : `DiagramFrame`, commun à tous
// les diagrammes ; inactifs sur le texte Mermaid. Le composant ne prévient pas d'une
// sélection faite par programme : l'élément trouvé est remonté ici à la page, comme un clic.

export type SequenceView = 'diagram' | 'source'

interface Props {
  mermaid: string
  extend: Record<string, unknown> | null
  /** Le dessin ou le texte Mermaid. */
  view: SequenceView
  /** Lecture seule : posée avant l'ajout de l'élément à la page. */
  readOnly?: boolean
  /** À chaque modification (indicateur « modifié »). */
  onChanged?: () => void
  /** À chaque sélection dans le dessin (vide : désélection). */
  onSelect?: (detail: SequenceSelectDetail) => void
  /** Une fois la séquence ouverte : l'élément, pour la boîte à outils et l'enregistrement. */
  onReady?: (element: SequenceElement) => void
}

export function SequenceEditor({ mermaid, extend, view, readOnly = false, onChanged, onSelect, onReady }: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const element = useRef<SequenceElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opened, setOpened] = useState(0)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ view, onChanged, onSelect, onReady })
  latest.current = { view, onChanged, onSelect, onReady }

  useEffect(() => {
    let cancelled = false
    const container = host.current
    setError(null)
    loadUrbanSequence()
      .then(() => {
        if (cancelled || !container) return
        const created = document.createElement(SEQUENCE_TAG) as SequenceElement
        created.readonly = readOnly
        created.toolbox = 'none'
        created.view = latest.current.view
        created.delegates = { textEditor: blockNoteTextEditor }
        created.addEventListener(SEQUENCE_CHANGE_EVENT, () => latest.current.onChanged?.())
        created.addEventListener(SEQUENCE_SELECT_EVENT, (event) => {
          // Pas de fenêtre intégrée : le panneau de propriétés d'Ossie prend le relais.
          event.preventDefault()
          const detail = (event as CustomEvent<SequenceSelectDetail>).detail
          if (detail) latest.current.onSelect?.(detail)
        })
        container.replaceChildren(created)
        try {
          created.setSource({ mermaid, extend })
        } catch (e) {
          // Un Mermaid illisible est montré par le composant ; seule une annexe qu'il ne
          // sait pas lire arrive ici.
          setError(e instanceof Error ? e.message : String(e))
          return
        }
        element.current = created
        setOpened((n) => n + 1)
        const base = sequenceNavigator(created)
        setNavigator({
          ...base,
          select: async (id) => {
            if (!(await base.select(id))) return false
            latest.current.onSelect?.({
              items: created.getSelection(),
              apply: (item, patch) => created.update(item, patch),
            })
            return true
          },
        })
        latest.current.onReady?.(created)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      element.current = null
      setNavigator(null)
      container?.replaceChildren()
    }
  }, [mermaid, extend, readOnly])

  useEffect(() => {
    const current = element.current
    if (current && opened > 0 && current.view !== view) current.view = view
  }, [view, opened])

  return (
    <>
      <ErrorList messages={error ? [t('cartoSeqEditorError', { message: error })] : []} />
      <DiagramFrame
        className="carto-seq-editor"
        label={t('cartoSeqEditor')}
        hostRef={host}
        navigator={navigator}
        active={view === 'diagram'}
      />
    </>
  )
}
