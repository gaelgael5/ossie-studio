import { useQuery } from '@tanstack/react-query'
import { api } from '../apiClient'
import { sanitizeSvg } from '../plantuml/sanitize'

// Catalogue d'icônes des séquences (feature 2299a04a, enabler 45ff9e2d) : ce que l'écran du
// catalogue et la fiche d'un type partagent.

export const SEQUENCE_ICONS_PATH = '/cartographie/icones-sequences'
/** La clé du schéma du type qui porte son icône (enabler 45ff9e2d). */
export const SEQUENCE_ICON_KEY = 'x-sequence-icon'

export function sequenceIconsKey(spaceId: string, branchId: string) {
  return ['sequence-icons', spaceId, branchId]
}

export function useSequenceIcons(spaceId: string, branchId: string, enabled = true) {
  return useQuery({
    queryKey: sequenceIconsKey(spaceId, branchId),
    queryFn: () => api.getSequenceIcons(spaceId, branchId),
    enabled,
  })
}

/** Le nom proposé pour un fichier déposé : « Serveur Acme.svg » → « serveur-acme ». Le
 * serveur reste juge (`sequence_icon_name_invalid`) ; ici, seulement une proposition. */
export function iconNameFromFile(fileName: string): string {
  return fileName
    .replace(/\.svg$/i, '')
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
    .replace(/-+$/, '')
}

/**
 * L'aperçu d'une icône, inséré dans la page pour que `currentColor` suive la couleur du texte
 * (critère 7 : le thème sombre). Une balise `<img>` l'isolerait mais figerait la couleur.
 * Le serveur refuse déjà un SVG qui porte script, `on…`, lien externe, `foreignObject` ou
 * image ; on repasse quand même par l'assainisseur des diagrammes : un fichier poussé
 * directement dans le dépôt et un défaut du contrôle serveur ne doivent pas suffire à
 * injecter du code dans la page des autres.
 */
export function SequenceIconPreview({ svg, large = false }: { svg: string; large?: boolean }) {
  return (
    <span
      className={`sequence-icon-preview${large ? ' sequence-icon-preview-lg' : ''}`}
      aria-hidden="true"
      dangerouslySetInnerHTML={{ __html: sanitizeSvg(svg).svg }}
    />
  )
}
