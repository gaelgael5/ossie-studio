import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DiagramFrame } from '../components/DiagramFrame'
import { ErrorList } from '../components/ErrorList'
import type { DiagramNavigator, RelatedNames } from '../diagramNavigator'
import { blockNoteTextEditor } from './SequenceDescription'
import {
  SEQUENCE_CHANGE_EVENT,
  SEQUENCE_SELECT_EVENT,
  SEQUENCE_TAG,
  loadUrbanSequence,
  sequenceLinkedSearch,
  sequenceNavigator,
} from './urbanSequence'
import type { SequenceElement, SequenceSelectDetail } from './urbanSequence'
import { NO_RELATION_STYLES, applyReferenceStyles } from './relationStyles'
import type { RelationStyles } from './relationStyles'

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
// les diagrammes ; inactifs sur le texte Mermaid. L'élément trouvé est sélectionné comme par
// un clic : le composant émet `urban-sequence-select`, la page montre ses propriétés. La
// recherche est confiée à Ossie (délégué `search`, urban-sequence 2.0.0) : un participant
// est aussi trouvé par le nom de l'objet lié, un message par celui de sa relation
// (`sequenceLinkedSearch`), et tous deux par le nom des objets que la cartographie relie à
// cet objet (`related`).
// Le style du trait des messages liés à une relation, par type (`setReferenceStyles`, ticket
// e64d1d6b) : donné avant `setSource`, pour que le premier dessin ait le bon trait, puis
// redonné quand la table change (liste des types relue). Lier ou délier un message dans le
// panneau de propriétés passe par le composant, qui redessine son trait aussitôt ; la table
// n'est jamais enregistrée.
// Icônes et écart entre participants (epic 35d47731) : le catalogue d'icônes de l'espace
// (`icons`) et l'écart effectif (`participantGap`) sont donnés avant `setSource`, pour que le
// premier dessin soit le bon quel que soit l'ordre d'arrivée, puis redonnés quand ils
// changent, sans recréer l'élément (la sélection et l'historique restent). L'icône d'un
// participant est la clé `icon` de son entrée d'annexe : le composant la lit, Ossie l'écrit
// par `apply`, comme le lien.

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
  /** De quoi lire les objets que la cartographie relie à ceux du diagramme : la recherche
   *  les trouve aussi par leur nom (`useRelatedNames`). Absent : pas de recherche par là. */
  related?: RelatedNames
  /** Le style du trait des messages, par slug du type de leur relation (ticket e64d1d6b) ;
   *  vide : la flèche Mermaid. */
  referenceStyles?: RelationStyles
  /** Le catalogue d'icônes résolu de l'espace, nom → SVG (propriété `icons` du composant). */
  icons?: Record<string, string>
  /** L'écart effectif entre participants, en px (propriété `participantGap`) ; absent : 42. */
  participantGap?: number
}

const NO_ICONS: Record<string, string> = {}

export function SequenceEditor({
  mermaid,
  extend,
  view,
  readOnly = false,
  onChanged,
  onSelect,
  onReady,
  related,
  referenceStyles = NO_RELATION_STYLES,
  icons = NO_ICONS,
  participantGap,
}: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const element = useRef<SequenceElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opened, setOpened] = useState(0)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ view, onChanged, onSelect, onReady, related })
  latest.current = { view, onChanged, onSelect, onReady, related }
  // La table voulue et celle déjà donnée à l'élément en place, comparées par leur contenu : la
  // liste des types relue rend un nouvel objet à chaque fois.
  const styles = useRef(referenceStyles)
  styles.current = referenceStyles
  const stylesApplied = useRef<string | null>(null)
  // Le catalogue et l'écart voulus, lus à la création de l'élément.
  const drawing = useRef({ icons, participantGap })
  drawing.current = { icons, participantGap }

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
        const linked = sequenceLinkedSearch((objects) => latest.current.related?.(objects) ?? Promise.resolve({}))
        created.delegates = { textEditor: blockNoteTextEditor, search: linked.delegate }
        created.addEventListener(SEQUENCE_CHANGE_EVENT, () => latest.current.onChanged?.())
        created.addEventListener(SEQUENCE_SELECT_EVENT, (event) => {
          // Pas de fenêtre intégrée : le panneau de propriétés d'Ossie prend le relais.
          event.preventDefault()
          const detail = (event as CustomEvent<SequenceSelectDetail>).detail
          if (detail) latest.current.onSelect?.(detail)
        })
        applyReferenceStyles(created, styles.current)
        stylesApplied.current = JSON.stringify(styles.current)
        created.icons = drawing.current.icons
        if (drawing.current.participantGap !== undefined) created.participantGap = drawing.current.participantGap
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
        setNavigator(sequenceNavigator(created, linked))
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

  const stylesKey = JSON.stringify(referenceStyles)
  useEffect(() => {
    const current = element.current
    if (!current || opened === 0 || stylesApplied.current === stylesKey) return
    applyReferenceStyles(current, styles.current)
    stylesApplied.current = stylesKey
  }, [stylesKey, opened])

  useEffect(() => {
    const current = element.current
    if (current && opened > 0 && current.icons !== icons) current.icons = icons
  }, [icons, opened])

  useEffect(() => {
    const current = element.current
    if (current && opened > 0 && participantGap !== undefined && current.participantGap !== participantGap) {
      current.participantGap = participantGap
    }
  }, [participantGap, opened])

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
