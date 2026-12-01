// Repère de construction ajouté à l'adresse des composants d'édition (bug 926b3dc1).
// Ces composants sont servis par le backend à une adresse fixe
// (`/api/archimate/urban-archimate.js`…). Un navigateur qui en avait gardé une copie
// avant l'en-tête `Cache-Control: no-cache` la croyait encore fraîche et ne redemandait
// rien : Gael voyait toujours urban-archimate 0.1.3 après le passage en 0.2.0. Le
// repère change à chaque construction du front, donc à chaque déploiement : l'adresse
// change, et l'ancienne copie n'est plus jamais servie.
declare const __BUILD_ID__: string

export const BUILD_ID: string = typeof __BUILD_ID__ === 'string' ? __BUILD_ID__ : 'dev'

export function withBuild(url: string): string {
  return `${url}${url.includes('?') ? '&' : '?'}v=${encodeURIComponent(BUILD_ID)}`
}
