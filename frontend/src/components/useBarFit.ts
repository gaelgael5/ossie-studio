import { useEffect, useLayoutEffect, type RefObject } from 'react'

/**
 * Ce que la barre du haut réduit quand elle ne tient pas sur une ligne, dans cet ordre
 * (Gael, 30/12/2026) : l'adresse mail en pastille, la vue par défaut en icône, l'espace sans
 * son intitulé et les entrées du menu plus serrées, la recherche en loupe, le logo sans le
 * nom. Le dessin de chacune est dans styles.css, sous `.topnav[data-fit~='…']`.
 */
export const REDUCTIONS = ['mail', 'view', 'space', 'search', 'brand'] as const

/** Sur une même ligne, tous les éléments se croisent en hauteur. */
function onOneLine(bar: HTMLElement): boolean {
  const boxes = [
    ...bar.querySelectorAll(':scope > .topnav-brand, :scope > .topnav-menu > *, :scope > .topnav-right > *'),
  ].map((element) => element.getBoundingClientRect())
  return Math.max(...boxes.map((box) => box.top)) <= Math.min(...boxes.map((box) => box.bottom))
}

/** Réduit la barre juste ce qu'il faut. Trop étroite pour tenir même réduite, elle garde
 * toutes les réductions et passe sur plusieurs lignes. */
export function fitBar(bar: HTMLElement): void {
  for (let count = 0; count <= REDUCTIONS.length; count++) {
    bar.dataset.fit = REDUCTIONS.slice(0, count).join(' ')
    if (onOneLine(bar)) return
  }
}

/**
 * La place est mesurée, et non déduite de la largeur de l'écran : ce que la barre contient
 * dépend des droits, de la langue, du nom de l'application et de celui de l'espace.
 *
 * L'attribut est posé directement sur la barre, avant l'affichage : une réduction n'est qu'un
 * dessin, et passer par un état React montrerait un instant la barre sur deux lignes.
 */
export function useBarFit(ref: RefObject<HTMLElement | null>): void {
  // À chaque rendu de la barre : son contenu a pu changer.
  useLayoutEffect(() => {
    if (ref.current) fitBar(ref.current)
  })
  // Et quand une largeur change sans rendu de la barre : fenêtre, police chargée, bouton
  // apparu dans le bloc de droite. L'observateur attend l'image suivante, parce que réduire
  // la barre change sa hauteur : le navigateur signale une erreur quand un observateur
  // modifie ce qu'il observe. La fenêtre est écoutée à part, pour ne pas sauter en la réduisant.
  useEffect(() => {
    const bar = ref.current
    if (!bar) return
    const fit = () => fitBar(bar)
    window.addEventListener('resize', fit)
    let frame = 0
    const observer =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            cancelAnimationFrame(frame)
            frame = requestAnimationFrame(fit)
          })
    for (const part of [bar, ...bar.children]) observer?.observe(part)
    return () => {
      window.removeEventListener('resize', fit)
      cancelAnimationFrame(frame)
      observer?.disconnect()
    }
  }, [ref])
}
