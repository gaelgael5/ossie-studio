/** Une taille en octets, lisible : « 512 o », « 3,4 Ko », « 2,1 Mo » (arrondie au dixième). */
export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} o`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 102.4) / 10} Ko`
  return `${Math.round(bytes / (1024 * 102.4)) / 10} Mo`
}
