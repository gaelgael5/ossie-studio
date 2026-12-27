import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { BlockNoteSchema, createCodeBlockSpec, defaultBlockSpecs, markdownToHTML } from '@blocknote/core'
import { en, fr } from '@blocknote/core/locales'
import { useCreateBlockNote } from '@blocknote/react'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/core/fonts/inter.css'
import '@blocknote/mantine/style.css'
import { renderErrorMessage, renderMermaid } from './mermaidRender'
import { isRemoteUrl, placeholdRemoteMedia, remoteLink } from './remoteMedia'
import { type GlossaryHighlight, glossaryExtension, glossaryKey } from '../definitions/glossaryHighlight'
import { useGlossaryHighlight } from '../definitions/useGlossary'

// Éditeur visuel des descriptions (page Curation, ticket docflow aeb2e429).
// Gael, 22/11/2026 : « j'insiste sur l'éditeur markdown. Reprenons le même que
// dans docflow. Il ressemble à celui de Confluence. » Docflow utilise BlockNote
// (éditeur par blocs, ProseMirror/TipTap) : on reprend le même composant public,
// pas un éditeur Markdown brut avec aperçu séparé (interdit par le ticket).
//
// Le stockage reste du Markdown (`x-description` de l'asset) : on convertit à
// l'ouverture et à l'enregistrement. Un diagramme est un bloc de code de langage
// `mermaid` (la clôture ```mermaid du Markdown, donc l'aller-retour est sans
// perte) ; son aperçu est rendu par Mermaid, la source s'édite au clic.

/** Aperçu d'un bloc ```mermaid : rendu asynchrone de Mermaid dans un conteneur
 * (rendu partagé avec la vue d'un diagramme de l'explorateur raw). */
function mermaidPreview(block: { content?: unknown }): { dom: HTMLElement } {
  const dom = document.createElement('div')
  dom.className = 'md-mermaid-preview'
  const content = Array.isArray(block.content) ? block.content : []
  const source = content
    .map((part: { text?: string }) => (typeof part?.text === 'string' ? part.text : ''))
    .join('')
  if (!source.trim()) return { dom }
  renderMermaid(source, 'md-mermaid')
    .then((svg) => {
      dom.innerHTML = svg
    })
    .catch((err: unknown) => {
      dom.textContent = renderErrorMessage(err)
      dom.classList.add('md-mermaid-error')
    })
  return { dom }
}

// Langages proposés pour un bloc de code. BlockNote lève « Language x is not supported »
// au rendu d'un bloc dont le langage n'est pas dans cette table, et toute la page tombe
// (Gael, 14/12/2026 : un SKILL.md de l'explorateur raw avec un bloc ```markdown). Les
// langues courantes des fichiers collectés y sont donc, et `knownLanguage` ramène tout
// autre langage à `text` avant le rendu (voir `safeCodeLanguages`).
const CODE_LANGUAGES: Record<
  string,
  { name: string; aliases?: string[]; createPreview?: typeof mermaidPreview }
> = {
  text: { name: 'Texte', aliases: ['txt', 'plain', 'plaintext'] },
  mermaid: { name: 'Mermaid', createPreview: mermaidPreview },
  markdown: { name: 'Markdown', aliases: ['md'] },
  json: { name: 'JSON', aliases: ['jsonc', 'json5'] },
  yaml: { name: 'YAML', aliases: ['yml'] },
  xml: { name: 'XML', aliases: ['xsd', 'wsdl'] },
  html: { name: 'HTML', aliases: ['htm'] },
  css: { name: 'CSS' },
  sql: { name: 'SQL', aliases: ['tsql', 'plsql', 'psql'] },
  bash: { name: 'Shell', aliases: ['sh', 'shell', 'zsh', 'console', 'powershell', 'ps1'] },
  csharp: { name: 'C#', aliases: ['cs', 'c#'] },
  java: { name: 'Java' },
  kotlin: { name: 'Kotlin', aliases: ['kt'] },
  javascript: { name: 'JavaScript', aliases: ['js', 'jsx', 'mjs'] },
  typescript: { name: 'TypeScript', aliases: ['ts', 'tsx'] },
  python: { name: 'Python', aliases: ['py'] },
  plantuml: { name: 'PlantUML', aliases: ['puml'] },
  graphql: { name: 'GraphQL', aliases: ['gql'] },
}

/** Le langage d'un bloc de code tel que la table le connaît : son nom, celui dont il est
 * un alias, ou `text`. Repli volontaire : un langage inconnu s'affiche en texte simple
 * plutôt que de faire tomber la page ; à l'enregistrement, sa clôture devient ```text. */
export function knownLanguage(language: unknown): string {
  const wanted = typeof language === 'string' ? language.trim().toLowerCase() : ''
  if (!wanted) return 'text'
  for (const [key, spec] of Object.entries(CODE_LANGUAGES)) {
    if (key === wanted || (spec.aliases ?? []).includes(wanted)) return key
  }
  return 'text'
}

type AnyBlock = { type: string; props?: Record<string, unknown>; children?: AnyBlock[] }

/** Les blocs lus d'un Markdown, chaque bloc de code ramené à un langage connu, enfants
 * compris (un bloc de code dans une liste). */
export function safeCodeLanguages<B extends AnyBlock>(blocks: B[]): B[] {
  return blocks.map((block) => {
    const children = block.children ? safeCodeLanguages(block.children) : block.children
    if (block.type !== 'codeBlock') return { ...block, children }
    const language = knownLanguage(block.props?.language)
    return { ...block, children, props: { ...block.props, language } }
  })
}

// Une image, une vidéo ou un son distant n'est pas chargé (ticket 06cf8e16) : le bloc
// s'affiche avec un lien vers son adresse à la place du média. Seul l'affichage change :
// le bloc garde son adresse, et le Markdown enregistré reste `![…](…)`.
// Une adresse locale et vide, que le rendu d'origine reçoit à la place de l'adresse
// distante : il dessine le bloc (légende, poignées) sans rien charger.
const NOTHING = 'data:,'

type MediaRender = (this: unknown, block: { props: Record<string, unknown> }, editor: unknown) => { dom: HTMLElement }

export function withoutRemoteMedia<S extends { implementation: object }>(spec: S): S {
  const render = (spec.implementation as { render?: MediaRender }).render
  if (!render) return spec
  const guarded: MediaRender = function (block, editor) {
    const url = typeof block.props.url === 'string' ? block.props.url : ''
    if (!isRemoteUrl(url)) return render.call(this, block, editor)
    const out = render.call(this, { ...block, props: { ...block.props, url: NOTHING } }, editor)
    const media = out.dom.querySelector('img, video, audio')
    const name = typeof block.props.name === 'string' ? block.props.name : ''
    media?.replaceWith(remoteLink(document, url, name || url))
    return out
  }
  return { ...spec, implementation: { ...spec.implementation, render: guarded } }
}

/** Les blocs d'un Markdown, lu sans charger aucun média distant : BlockNote lit le HTML
 *  du Markdown dans un élément de la page, où une image partirait déjà. Les adresses
 *  distantes y passent masquées, puis sont rendues aux blocs. */
export function parseMarkdownBlocks<B extends AnyBlock>(editor: { tryParseHTMLToBlocks: (html: string) => B[] }, markdown: string): B[] {
  const { html, originals } = placeholdRemoteMedia(markdownToHTML(markdown))
  const restore = (blocks: B[]): B[] =>
    blocks.map((block) => {
      const url = block.props?.url
      const original = typeof url === 'string' ? originals.get(url) : undefined
      const props = original === undefined ? block.props : { ...block.props, url: original }
      return { ...block, props, children: block.children ? restore(block.children as B[]) : block.children }
    })
  const blocks = editor.tryParseHTMLToBlocks(html)
  return originals.size === 0 ? blocks : restore(blocks)
}

const MEDIA_BLOCKS = new Set(['image', 'video', 'audio'])

function escapeAttribute(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

/** Le Markdown des blocs, écrit sans charger aucun média distant : l'export de BlockNote
 *  crée l'image ou la vidéo dans la page pour la décrire, et le navigateur la chargerait.
 *  Les adresses distantes y passent masquées, puis sont remises dans le texte, telles que
 *  BlockNote les écrit (brutes en Markdown, échappées dans un attribut HTML). */
export function blocksToMarkdownSafely<B extends AnyBlock>(editor: { blocksToMarkdownLossy: (blocks: B[]) => string }, blocks: B[]): string {
  const originals: string[] = []
  const mask = (list: B[]): B[] =>
    list.map((block) => {
      const url = block.props?.url
      const masked =
        MEDIA_BLOCKS.has(block.type) && typeof url === 'string' && isRemoteUrl(url)
          ? { ...block.props, url: `${NOTHING}ossie-remote-${originals.push(url) - 1}` }
          : block.props
      return { ...block, props: masked, children: block.children ? mask(block.children as B[]) : block.children }
    })
  const md = editor.blocksToMarkdownLossy(mask(blocks))
  if (originals.length === 0) return md
  return md.replace(/(\b(?:src|href|poster)=")?data:,ossie-remote-(\d+)(?!\d)/g, (_, attribute: string | undefined, index: string) => {
    const url = originals[Number(index)]
    return attribute ? attribute + escapeAttribute(url) : url
  })
}

export const editorSchema = BlockNoteSchema.create({
  blockSpecs: {
    ...defaultBlockSpecs,
    image: withoutRemoteMedia(defaultBlockSpecs.image),
    video: withoutRemoteMedia(defaultBlockSpecs.video),
    audio: withoutRemoteMedia(defaultBlockSpecs.audio),
    codeBlock: createCodeBlockSpec({
      defaultLanguage: 'text',
      supportedLanguages: CODE_LANGUAGES,
    }),
  },
})

export interface MarkdownEditorHandle {
  getMarkdown: () => string
}

// Ticket C6 : la conversion Markdown → blocs → Markdown de BlockNote perd ou déplace des
// éléments (image dans une phrase, commentaire HTML, titre d'un lien, liste imbriquée,
// échappements…). Ouvrir un texte et l'enregistrer sans rien changer ne doit pas le
// réécrire : tant que le document est celui du chargement, le texte enregistré est le
// texte reçu, à l'octet près. La conversion elle-même n'est pas corrigée ici.

/** Le Markdown du document courant de l'éditeur, tel que BlockNote l'écrit. */
export function editorMarkdown<B extends AnyBlock>(editor: { document: B[]; blocksToMarkdownLossy: (blocks: B[]) => string }): string {
  const md = blocksToMarkdownSafely(editor, editor.document)
  return md.trim() === '' ? '' : md.replace(/\n+$/, '\n')
}

/** Le texte à enregistrer : le texte reçu (`initial`) tant que le document réécrit est
 *  celui du chargement (`loaded`), y compris après une modification annulée ; sinon le
 *  texte réécrit, qui porte la modification de la personne. */
export function savedMarkdown(current: string, loaded: string, initial: string): string {
  return current === loaded ? initial : current
}

/** Ce que l'ouverture peut faire disparaître du texte et que l'écran signale. */
export type LostOnOpen = 'image' | 'comment' | 'title' | 'html'

const LOST_PATTERNS: [LostOnOpen, RegExp][] = [
  // Une image `![alt](adresse)` : son adresse doit se retrouver dans le texte réécrit.
  ['image', /!\[[^\]]*\]\(\s*<?([^\s)>]+)/g],
  ['comment', /<!--[\s\S]*?-->/g],
  // Le titre d'un lien ou d'une image : `[texte](adresse "titre")`.
  ['title', /\]\(\s*<?[^\s)>]+>?\s+(?:"[^"]*"|'[^']*'|\([^)]*\))\s*\)/g],
  // Une balise HTML (`<b>`, `</details>`, `<br/>`) ; une adresse `<https://…>` n'en est pas une.
  ['html', /<\/?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?\/?>/g],
]

/** Les sortes d'éléments du texte reçu que l'ouverture a fait disparaître : comptées dans
 *  le texte reçu et dans le texte réécrit au chargement ; une image est perdue quand son
 *  adresse ne se retrouve plus. Repérage volontairement simple : il sert à avertir. */
export function lostOnOpen(initial: string, rewritten: string): LostOnOpen[] {
  const lost: LostOnOpen[] = []
  for (const [kind, pattern] of LOST_PATTERNS) {
    const before = [...initial.matchAll(pattern)]
    if (before.length === 0) continue
    const gone =
      kind === 'image'
        ? before.some((m) => !rewritten.includes(m[1]))
        : [...rewritten.matchAll(pattern)].length < before.length
    if (gone) lost.push(kind)
  }
  return lost
}

/**
 * Éditeur visuel (BlockNote) d'un texte stocké en Markdown. `onReady` reçoit de
 * quoi relire le Markdown courant (l'appelant décide quand enregistrer) ;
 * `onChange`, facultatif, reçoit le Markdown à chaque modification de la personne
 * (description d'un élément d'une séquence, délégué `textEditor` d'urban-sequence).
 */
export default function MarkdownEditor({
  initial,
  editable = true,
  onReady,
  onChange,
  label,
  fill = false,
}: {
  initial: string
  editable?: boolean
  // Remplit son conteneur (fenêtre de rédaction, bug 156b4e53) : un clic dans
  // le vide sous le texte place le curseur à la fin, comme dans Confluence.
  fill?: boolean
  onReady: (handle: MarkdownEditorHandle) => void
  onChange?: (markdown: string) => void
  label: string
}) {
  const { t, i18n } = useTranslation()
  const dictionary = useMemo(() => (i18n.language?.startsWith('en') ? en : fr), [i18n.language])
  // Les termes du glossaire repérés en lecture seulement (ticket 39a9960d) : des
  // décorations à l'affichage, rien n'est écrit dans le texte. L'extension lit le
  // glossaire dans `glossary`, mis à jour quand il arrive.
  const highlight = useGlossaryHighlight(!editable)
  const glossary = useRef<GlossaryHighlight | null>(null)
  const extensions = useMemo(() => [glossaryExtension(glossary)], [])
  const editor = useCreateBlockNote({ schema: editorSchema, dictionary, extensions }, [dictionary])
  // Le chargement du texte initial n'est pas une modification de la personne : seul un
  // Markdown différent du dernier connu remonte par `onChange`.
  const loaded = useRef(false)
  const known = useRef('')
  // Le texte réécrit au chargement : tant que le document le redonne, rien n'a changé et
  // c'est le texte reçu qui s'enregistre (ticket C6).
  const opened = useRef({ initial: '', rewritten: '' })
  // Ce que l'ouverture a fait disparaître, et si la personne a modifié le texte : les
  // deux ensemble font afficher l'avertissement.
  const [lost, setLost] = useState<LostOnOpen[]>([])
  const [modified, setModified] = useState(false)
  const markdown = () => {
    const { initial: received, rewritten } = opened.current
    return savedMarkdown(editorMarkdown(editor), rewritten, received)
  }

  useEffect(() => {
    loaded.current = false
    const blocks = safeCodeLanguages(parseMarkdownBlocks(editor, initial))
    if (blocks.length > 0) editor.replaceBlocks(editor.document, blocks)
    const rewritten = editorMarkdown(editor)
    opened.current = { initial, rewritten }
    setLost(lostOnOpen(initial, rewritten))
    setModified(false)
    known.current = initial
    loaded.current = true
    onReady({ getMarkdown: markdown })
    // Le texte initial n'est lu qu'à l'ouverture de la fenêtre.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editor])

  useEffect(() => {
    glossary.current = highlight
    editor.transact((tr) => tr.setMeta(glossaryKey, true))
  }, [editor, highlight])

  return (
    <div
      className={fill ? 'md-editor md-editor-fill' : 'md-editor'}
      aria-label={label}
      onMouseDown={(e) => {
        if (!fill || !editable || e.target !== e.currentTarget) return
        e.preventDefault()
        const last = editor.document[editor.document.length - 1]
        editor.focus()
        if (last) editor.setTextCursorPosition(last, 'end')
      }}
    >
      {modified && lost.length > 0 ? (
        <p className="banner banner-warn md-editor-lost" role="status">
          {t('markdownEditor.lostOnOpen', {
            kinds: lost.map((kind) => t(`markdownEditor.lost.${kind}`)).join(', '),
          })}
        </p>
      ) : null}
      <BlockNoteView
        editor={editor}
        editable={editable}
        theme="light"
        onChange={
          onChange || lost.length > 0
            ? () => {
                if (!loaded.current) return
                const md = markdown()
                setModified(md !== opened.current.initial)
                if (!onChange || md === known.current) return
                known.current = md
                onChange(md)
              }
            : undefined
        }
      />
    </div>
  )
}
