// Les sauts de ligne d'un texte de séquence (bug b1ac1839). Mermaid n'a pas de saut de ligne
// dans une ligne de note ou de message : il s'écrit `<br/>` (ou `<br>`, `<br />`, quelle que
// soit la casse). Le composant urban-sequence garde ces balises telles quelles dans `label` /
// `text` et les remplace à l'affichage ; l'inspecteur, lui, montre de vraies lignes.
// Fonctions pures : la conversion se teste sans écran.

const BREAK = /<br\s*\/?>/gi

/** Le texte du Mermaid vu comme des lignes : chaque forme de la balise devient un saut de
 *  ligne. Les autres balises (`<b>`, `a < b`) restent telles quelles. */
export function brToLines(text: string): string {
  return text.replace(BREAK, '\n')
}

/** Les lignes saisies, prêtes pour le Mermaid : une seule forme de balise (`<br/>`), et
 *  aucun saut de ligne réel, qui couperait la ligne Mermaid en deux (retours chariot
 *  collés depuis Windows compris). Rien n'est rogné : les espaces de bout de ligne sont
 *  ceux de la saisie, c'est le composant qui rogne ce qu'il rogne. */
export function linesToBr(text: string): string {
  return text.replace(/\r\n|\r|\n/g, '<br/>')
}

/** Deux textes qui ne diffèrent que par la forme de la balise ou des fins de ligne sont le
 *  même texte : ouvrir l'inspecteur ne doit rien modifier. */
export function sameText(a: string, b: string): boolean {
  const lines = (s: string) => brToLines(s).replace(/\r\n|\r/g, '\n')
  return lines(a) === lines(b)
}

/** Les mêmes lignes à la rognure près (bout de ligne et bout de texte) : sert à reconnaître
 *  la saisie en cours quand le composant a rogné ce qu'elle porte (espace tapée en fin de
 *  ligne), sans remplacer la saisie par le texte rogné. */
export function sameLines(a: string, b: string): boolean {
  const squash = (s: string) =>
    brToLines(s)
      .replace(/\r\n|\r/g, '\n')
      .split('\n')
      .map((l) => l.trim())
      .join('\n')
      .trim()
  return squash(a) === squash(b)
}
