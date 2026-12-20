import { useEffect, useMemo, useRef } from 'react'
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
  const { i18n } = useTranslation()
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
  const markdown = () => {
    const md = blocksToMarkdownSafely(editor, editor.document)
    return md.trim() === '' ? '' : md.replace(/\n+$/, '\n')
  }

  useEffect(() => {
    loaded.current = false
    const blocks = safeCodeLanguages(parseMarkdownBlocks(editor, initial))
    if (blocks.length > 0) editor.replaceBlocks(editor.document, blocks)
    known.current = markdown()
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
      <BlockNoteView
        editor={editor}
        editable={editable}
        theme="light"
        onChange={
          onChange
            ? () => {
                if (!loaded.current) return
                const md = markdown()
                if (md === known.current) return
                known.current = md
                onChange(md)
              }
            : undefined
        }
      />
    </div>
  )
}
