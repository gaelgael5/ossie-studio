import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode, KeyboardEvent as ReactKeyboardEvent, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import type { DiagramMatch, DiagramNavigator } from '../diagramNavigator'
import { isMac } from '../imports/jsltKeys'
import { Icon } from './IconButton'
import { SHORTCUTS, useShortcutText, useShortcuts, withShortcut } from './shortcuts'

// Le cadre d'un diagramme, commun à tous les langages (modèle ArchiMate, processus BPMN,
// décision DMN, séquence, classes et entité-relation). Gael : « pour chaque type de DSL, une
// recherche dans le diagramme (Ctrl ou Commande + F), une fenêtre de recherche avec
// auto-complétion, un clic sur l'élément sélectionne l'objet ; et pouvoir cliquer quelque
// part pour recentrer le diagramme, bien proportionné. »
//
// Le cadre porte la classe de la zone (sa taille, sa bordure : rien ne change pour les
// pages) et contient une fine barre d'outils puis la zone où l'éditeur monte son élément.
// Les outils sont dans une barre à eux, pas posés sur le dessin : chaque composant occupe
// déjà ses coins (onglets de vues, zoom, « Supprimer », panneau de propriétés…), différents
// d'un composant à l'autre.
//
// - « Rechercher » (ou Ctrl/Commande + F) ouvre la fenêtre : les objets dont le nom
//   correspond au texte, au fil de la frappe ; ↑/↓ pour parcourir, Entrée ou un clic pour
//   sélectionner l'objet dans le dessin (le composant l'amène à l'écran), Échap pour fermer.
//   Chaque ligne montre le libellé de l'objet et son code (sa clé). Un objet est aussi
//   trouvé par le nom de l'objet de la cartographie auquel il est lié (« lié à … »), ou d'un
//   objet que la cartographie lui relie par une relation (« relié à … ») : la ligne le dit.
// - « Recentrer » centre le dessin dans sa zone, à une taille lisible.
// Tout passe par `DiagramNavigator` : le cadre ne connaît aucun composant. Un écran peut
// ajouter ses propres outils à la suite (`tools`, « Légende » d'un modèle, ticket 87a8eec1) :
// ils sont à lui, raccourci compris.

interface Props {
  /** Classe de la zone : celle qui lui donne sa taille et son cadre. */
  className: string
  /** Nom de la zone, pour les lecteurs d'écran. */
  label: string
  /** La zone où l'éditeur monte son élément. */
  hostRef: RefObject<HTMLDivElement | null>
  /** De quoi chercher, sélectionner et cadrer ; `null` tant que le diagramme n'est pas ouvert. */
  navigator: DiagramNavigator | null
  /** Faux quand le dessin n'est pas ce qui est affiché (table d'une décision, texte Mermaid
   *  d'une séquence) : outils inactifs, raccourci laissé au navigateur. */
  active?: boolean
  /** Les outils propres à l'écran, après « Recentrer ». */
  tools?: ReactNode
}

/** Au-delà, la liste demande de préciser : on ne parcourt pas 300 lignes au clavier. */
const SHOWN = 50

export function DiagramFrame({ className, label, hostRef, navigator, active = true, tools }: Props) {
  const { t } = useTranslation()
  const frame = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const searchId = useId()
  const [open, setOpen] = useState(false)
  // Change à chaque Ctrl/Commande + F : la fenêtre déjà ouverte reprend le clavier.
  const [asked, setAsked] = useState(0)
  // Le dernier texte cherché revient à la réouverture, sélectionné (comme la recherche du
  // navigateur) : on le retape par-dessus, ou on rejoue la même recherche.
  const [query, setQuery] = useState('')
  const usable = navigator !== null && active
  const shortcut = isMac() ? '⌘F' : 'Ctrl+F'
  const keyText = useShortcutText()
  const fitShortcut = keyText(SHORTCUTS.fit)

  // « Recentrer » au clavier (ticket fe227f74) : Alt + R, par le même écouteur que les autres
  // raccourcis Alt de l'écran. Un cadre masqué (onglet caché) ne recadre rien.
  useShortcuts([
    {
      shortcut: SHORTCUTS.fit,
      enabled: usable,
      run: () => {
        if ((frame.current?.getClientRects().length ?? 0) > 0) navigator?.fit()
      },
    },
  ])

  // Diagramme fermé, ou dessin masqué : la fenêtre n'a plus rien à chercher.
  useEffect(() => {
    if (!usable) setOpen(false)
  }, [usable])

  // Ctrl/Commande + F, écouté sur la fenêtre (en capture, comme Ctrl+S) : les composants
  // gardent le clavier dans leur racine d'ombre, le cadre ne le verrait pas autrement.
  useEffect(() => {
    if (!usable) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== 'f') return
      const box = frame.current
      // Un autre cadre a déjà pris le raccourci ; ou celui-ci n'est pas affiché.
      if (e.defaultPrevented || !box || box.getClientRects().length === 0) return
      if (keepsShortcut(e.target)) return
      e.preventDefault()
      setOpen(true)
      setAsked((n) => n + 1)
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [usable])

  return (
    <div ref={frame} className={`${className} diagram-frame`} role="region" aria-label={label}>
      <div className="diagram-frame-bar" role="toolbar" aria-label={t('diagramTools')}>
        <button
          ref={trigger}
          type="button"
          className="btn btn-sm diagram-frame-tool"
          title={t('diagramSearchTitle', { shortcut })}
          disabled={!usable}
          aria-expanded={open}
          aria-controls={open ? searchId : undefined}
          onClick={() => setOpen((o) => !o)}
        >
          <Icon name="search" />
          {t('diagramSearch')}
          <kbd className="diagram-frame-kbd">{shortcut}</kbd>
        </button>
        <button
          type="button"
          className="btn btn-sm diagram-frame-tool"
          title={withShortcut(t('diagramFitTitle'), fitShortcut)}
          disabled={!usable}
          onClick={() => navigator?.fit()}
        >
          <Icon name="center" />
          {t('diagramFit')}
        </button>
        {tools}
      </div>
      <div ref={hostRef} className="diagram-frame-host" />
      {open && navigator ? (
        <DiagramSearch
          id={searchId}
          navigator={navigator}
          query={query}
          onQuery={setQuery}
          asked={asked}
          keep={trigger}
          onClose={(refocus) => {
            setOpen(false)
            if (refocus) trigger.current?.focus()
          }}
        />
      ) : null}
    </div>
  )
}

/** Vrai quand le raccourci doit rester à ce qui a le clavier : une fenêtre d'Ossie ouverte
 * par-dessus la page, ou un éditeur de texte qui a sa propre recherche. */
function keepsShortcut(target: EventTarget | null): boolean {
  if (document.querySelector('[role="dialog"], dialog[open]')) return true
  return target instanceof Element && target.closest('.monaco-editor, .CodeMirror, .cm-editor') !== null
}

/** Un caractère ramené à sa forme de comparaison : sans accent, en minuscule. Un caractère
 * dont la forme n'a pas une seule lettre (« œ », « ß ») reste tel quel, pour que le rang
 * d'une lettre soit le même dans le texte et dans sa forme de comparaison. */
function fold(char: string): string {
  const base = char.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
  return base.length === char.length ? base : char.toLowerCase()
}

/** Où le texte cherché se trouve dans le libellé (casse et accents ignorés), pour le mettre
 * en gras ; `null` quand il n'y est pas tel quel (le composant a trouvé l'objet autrement :
 * par son identifiant, ou espaces ignorés). */
export function matchRange(label: string, query: string): [number, number] | null {
  const needle = Array.from(query.trim(), fold).join('')
  if (needle === '') return null
  const start = Array.from(label, fold).join('').indexOf(needle)
  return start === -1 ? null : [start, start + needle.length]
}

function Highlighted({ label, query }: { label: string; query: string }) {
  const range = matchRange(label, query)
  if (!range) return <>{label}</>
  return (
    <>
      {label.slice(0, range[0])}
      <mark className="diagram-search-mark">{label.slice(range[0], range[1])}</mark>
      {label.slice(range[1])}
    </>
  )
}

/** Ce qui a fait trouver l'objet quand ce n'est pas son libellé : l'objet de la cartographie
 * auquel il est lié, sinon un objet que la cartographie lui relie. */
function Reason({ match, query }: { match: DiagramMatch; query: string }) {
  const { t } = useTranslation()
  const name = match.linked ?? match.related
  if (name === undefined) return null
  return (
    <span className="diagram-search-why">
      {t(match.linked !== undefined ? 'diagramSearchLinked' : 'diagramSearchRelated')}{' '}
      <Highlighted label={name} query={query} />
    </span>
  )
}

function DiagramSearch({
  id,
  navigator,
  query,
  onQuery,
  asked,
  keep,
  onClose,
}: {
  id: string
  navigator: DiagramNavigator
  query: string
  onQuery: (query: string) => void
  /** Change quand la recherche est redemandée au clavier : le champ reprend le clavier. */
  asked: number
  /** Le bouton qui ouvre la fenêtre : un clic dessus la referme lui-même. */
  keep: RefObject<HTMLElement | null>
  /** `refocus` : rendre le clavier au bouton (fermeture au clavier, sans objet choisi). */
  onClose: (refocus: boolean) => void
}) {
  const { t } = useTranslation()
  const listId = useId()
  const panel = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const [active, setActive] = useState(0)
  // L'objet choisi n'est plus dans le diagramme (retiré entre la recherche et le clic).
  const [gone, setGone] = useState(false)

  // `null` : la première réponse n'est pas encore arrivée (rien à dire sur le résultat).
  const [matches, setMatches] = useState<DiagramMatch[] | null>(null)
  // La recherche est une promesse : seule la réponse au dernier texte saisi est gardée. Une
  // recherche refusée (délégué en échec, diagramme retiré) ne trouve rien.
  useEffect(() => {
    let stale = false
    navigator
      .search(query.trim())
      .catch((): DiagramMatch[] => [])
      .then((found) => {
        if (!stale) setMatches(found)
      })
    return () => {
      stale = true
    }
  }, [navigator, query])
  const shown = (matches ?? []).slice(0, SHOWN)
  const current = Math.min(active, Math.max(shown.length - 1, 0))

  // À l'ouverture, et à chaque Ctrl/Commande + F : le clavier dans le champ, le dernier
  // texte sélectionné.
  useEffect(() => {
    input.current?.focus()
    input.current?.select()
  }, [asked])

  // Un clic ailleurs referme la fenêtre (le bouton « Rechercher » la referme lui-même).
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (panel.current?.contains(target) || keep.current?.contains(target)) return
      close.current(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [keep])

  // La ligne active reste visible quand on parcourt la liste au clavier.
  useEffect(() => {
    document.getElementById(`${listId}-${current}`)?.scrollIntoView({ block: 'nearest' })
  }, [listId, current])

  const pick = async (match: DiagramMatch | undefined) => {
    if (!match) return
    let found = false
    try {
      found = await navigator.select(match.id)
    } catch {
      found = false
    }
    if (found) onClose(false)
    else setGone(true)
  }

  const onKeyDown = (e: ReactKeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive(Math.min(current + 1, shown.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive(Math.max(current - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      void pick(shown[current])
    } else if (e.key === 'Escape') {
      // Échap ferme la fenêtre, et rien d'autre (ni la sélection du dessin, ni une page).
      e.preventDefault()
      e.stopPropagation()
      onClose(true)
    }
  }

  return (
    <div ref={panel} id={id} className="diagram-search" role="search" aria-label={t('diagramSearchWindow')}>
      <input
        ref={input}
        className="input"
        type="text"
        role="combobox"
        aria-expanded="true"
        aria-autocomplete="list"
        aria-controls={listId}
        aria-activedescendant={shown[current] ? `${listId}-${current}` : undefined}
        aria-label={t('diagramSearchPlaceholder')}
        placeholder={t('diagramSearchPlaceholder')}
        autoComplete="off"
        spellCheck={false}
        value={query}
        onChange={(e) => {
          onQuery(e.target.value)
          setActive(0)
          setGone(false)
        }}
        onKeyDown={onKeyDown}
      />
      {gone ? (
        <p className="diagram-search-note text-danger" role="alert">
          {t('diagramSearchGone')}
        </p>
      ) : null}
      <ul className="diagram-search-list" role="listbox" id={listId} aria-label={t('diagramSearchResults')}>
        {shown.map((match, i) => (
          <li
            key={match.id}
            id={`${listId}-${i}`}
            role="option"
            aria-selected={i === current}
            className={`diagram-search-option${i === current ? ' active' : ''}`}
            onMouseEnter={() => setActive(i)}
            // Le champ garde le clavier : le clic choisit, sans passer par une perte de focus.
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => void pick(match)}
          >
            <span className="diagram-search-main">
              <span className="diagram-search-label">
                <Highlighted label={match.label} query={query} />
              </span>
              <Reason match={match} query={query} />
            </span>
            {match.detail ? (
              <span className="diagram-search-detail mono" title={t('diagramSearchCode')}>
                {match.detail}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
      {matches === null ? null : matches.length === 0 ? (
        <p className="diagram-search-note muted" role="status">
          {query.trim() === '' ? t('diagramSearchNothing') : t('diagramSearchEmpty')}
        </p>
      ) : matches.length > SHOWN ? (
        <p className="diagram-search-note muted" role="status">
          {t('diagramSearchMore', { count: matches.length - SHOWN })}
        </p>
      ) : null}
    </div>
  )
}
