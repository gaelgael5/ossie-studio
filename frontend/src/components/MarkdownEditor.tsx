import { useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { BlockNoteSchema, createCodeBlockSpec, defaultBlockSpecs } from '@blocknote/core'
import { en, fr } from '@blocknote/core/locales'
import { useCreateBlockNote } from '@blocknote/react'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/core/fonts/inter.css'
import '@blocknote/mantine/style.css'
import { renderErrorMessage, renderMermaid } from './mermaidRender'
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

export const editorSchema = BlockNoteSchema.create({
  blockSpecs: {
    ...defaultBlockSpecs,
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
    const md = editor.blocksToMarkdownLossy(editor.document)
    return md.trim() === '' ? '' : md.replace(/\n+$/, '\n')
  }

  useEffect(() => {
    loaded.current = false
    const blocks = safeCodeLanguages(editor.tryParseMarkdownToBlocks(initial))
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
