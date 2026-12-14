import { describe, expect, it } from 'vitest'
import { detectSequenceFormat, mermaidFrontMatter, mermaidTitle } from './sequenceFormat'

// Détection du format d'un diagramme de séquence collé (ticket 03a34bd2). Exemples
// inventés : une boutique en ligne et sa banque.

const PLANTUML = '@startuml\ntitle Passage de commande\nparticipant Client\nClient -> Boutique : commande\nBoutique --> Client : confirmation\n@enduml'
const MERMAID = 'sequenceDiagram\n  participant client as Client\n  client->>boutique: commande\n'

function formatOf(text: string): string {
  const found = detectSequenceFormat(text)
  return found.kind === 'sequence' ? found.format : found.kind
}

describe('detectSequenceFormat — texte collé', () => {
  it('PlantUML avec @startuml … @enduml', () => {
    expect(detectSequenceFormat(PLANTUML)).toEqual({ kind: 'sequence', format: 'plantuml', text: PLANTUML, fenced: false })
    // Sans participant ni message : @startuml suffit, le convertisseur dira si ce n'est
    // pas une séquence.
    expect(formatOf('@startuml\nclass Commande\n@enduml')).toBe('plantuml')
  })

  it('PlantUML sans bornes : reconnu à ses participants ou à ses messages', () => {
    expect(formatOf('participant Client\nactor Banque\n')).toBe('plantuml')
    expect(formatOf("' commentaire\nClient -> Boutique : commande\nBoutique --> Client\n")).toBe('plantuml')
    expect(formatOf('"Service de paiement" ->> Banque : débit')).toBe('plantuml')
    expect(formatOf('Boutique <-- Banque : refus')).toBe('plantuml')
    expect(formatOf('Client -[#blue]> Boutique : panier')).toBe('plantuml')
  })

  it('Mermaid sequenceDiagram, précédé ou non d’un front matter et de commentaires %%', () => {
    expect(detectSequenceFormat(MERMAID)).toEqual({ kind: 'sequence', format: 'mermaid', text: MERMAID.trim(), fenced: false })
    expect(formatOf(`---\ntitle: Commande\nconfig:\n  theme: forest\n---\n${MERMAID}`)).toBe('mermaid')
    expect(formatOf(`%% la commande\n%%{init: {"theme": "neutral"}}%%\n\n${MERMAID}`)).toBe('mermaid')
  })

  it('un bloc Markdown ```mermaid ou ```plantuml : l’enveloppe est retirée, sa langue fait le format', () => {
    expect(detectSequenceFormat('```mermaid\n' + MERMAID + '```')).toEqual({
      kind: 'sequence',
      format: 'mermaid',
      text: MERMAID.trimEnd(),
      fenced: true,
    })
    // La langue décide, même pour un PlantUML sans bornes ni flèche reconnue.
    expect(detectSequenceFormat('~~~plantuml\nskinparam monochrome true\n~~~')).toEqual({
      kind: 'sequence',
      format: 'plantuml',
      text: 'skinparam monochrome true',
      fenced: true,
    })
    expect(formatOf('```puml\nClient -> Boutique\n```')).toBe('plantuml')
    // Sans langue : le contenu décide.
    expect(formatOf('```\n' + MERMAID + '```')).toBe('mermaid')
  })

  it('un classDiagram, un flowchart, un stateDiagram ou du texte : refusés, même avec des flèches -->', () => {
    expect(formatOf('classDiagram\n  Commande --> Client\n  Commande <|-- CommandeExpress\n')).toBe('refused')
    expect(formatOf('flowchart LR\n  Panier --> Paiement\n')).toBe('refused')
    expect(formatOf('graph TD\n  A-->B\n')).toBe('refused')
    expect(formatOf('stateDiagram-v2\n  Ouverte --> Payee\n')).toBe('refused')
    expect(formatOf('---\ntitle: Flux\n---\nflowchart LR\n  A --> B\n')).toBe('refused')
    expect(formatOf('Bonjour, voici le diagramme : le client paie -> la boutique livre.')).toBe('refused')
    expect(formatOf('@startmindmap\n* Boutique\n** Client -> Boutique\n@endmindmap')).toBe('refused')
    // Un autre @start… reste refusé même quand une ligne a l'allure d'un message, et même
    // annoncé dans un bloc ```plantuml.
    expect(formatOf('@startgantt\nCommande -> Livraison\n@endgantt')).toBe('refused')
    expect(formatOf('```plantuml\n@startmindmap\n* Boutique\n@endmindmap\n```')).toBe('refused')
    // Un bloc ```mermaid qui n'est pas une séquence reste refusé.
    expect(formatOf('```mermaid\nflowchart LR\n  A --> B\n```')).toBe('refused')
    // Le texte refusé reste disponible pour forcer le format.
    expect(detectSequenceFormat('```mermaid\nflowchart LR\n```')).toEqual({ kind: 'refused', text: 'flowchart LR' })
  })

  it('du vide (ou un bloc Markdown vide) : rien', () => {
    expect(detectSequenceFormat('')).toEqual({ kind: 'empty' })
    expect(detectSequenceFormat('  \n\t\n')).toEqual({ kind: 'empty' })
    expect(detectSequenceFormat('```mermaid\n```')).toEqual({ kind: 'empty' })
  })
})

describe('le titre et le front matter d’un Mermaid collé', () => {
  it('le front matter est retiré, son title repris', () => {
    expect(mermaidFrontMatter(`---\ntitle: "Passage de commande"\n---\n${MERMAID}`)).toEqual({ mermaid: MERMAID, title: 'Passage de commande' })
    expect(mermaidFrontMatter(MERMAID)).toEqual({ mermaid: MERMAID, title: null })
    // Un --- sans fermeture n'est pas un front matter.
    expect(mermaidFrontMatter('---\ntitle: Commande\nsequenceDiagram\n')).toEqual({ mermaid: '---\ntitle: Commande\nsequenceDiagram\n', title: null })
  })

  it('la ligne title d’un sequenceDiagram, avec ou sans deux-points', () => {
    expect(mermaidTitle('sequenceDiagram\n  title Passage de commande\n  a->>b: x')).toBe('Passage de commande')
    expect(mermaidTitle('sequenceDiagram\n  title: Retour\n')).toBe('Retour')
    expect(mermaidTitle(MERMAID)).toBeNull()
  })
})
