import type { TFunction } from 'i18next'

/** Un problème rendu par le serveur pour un fichier de la cartographie. */
export interface FileProblem {
  code: string
  field?: string
  detail?: string
}

/**
 * Le libellé traduit d'un problème (`cartoProblem_<code>`), ou '' s'il n'en a pas.
 * Le code brut n'est montré qu'en repli : Gael, 03/12/2026, devant
 * « Fichier du type : flow_operation_unknown contrats » — « le message n'est pas super
 * parlant ».
 */
export function problemLabel(t: TFunction, p: FileProblem): string {
  return t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: '' })
}

/**
 * Une ligne lisible pour un problème du fichier d'un type, d'un modèle ou d'un
 * processus : le libellé traduit puis l'endroit du fichier ; sans libellé, le code
 * brut (`cartoFileProblem`).
 */
export function fileProblemLine(t: TFunction, p: FileProblem): string {
  const label = problemLabel(t, p)
  return label
    ? `${label}${p.field ? ` — ${p.field}` : ''}`
    : t('cartoFileProblem', { code: p.code, field: p.field || p.detail })
}

/**
 * Une ligne lisible pour un problème du fichier d'un objet : la propriété concernée,
 * puis le libellé traduit. Sans libellé, le code brut, attribué au fichier de l'objet
 * (et non « du type », comme le disait l'ancien message).
 */
export function objectProblemLine(t: TFunction, p: FileProblem): string {
  const label = problemLabel(t, p)
  if (!label) return t('cartoObjectFileProblem', { code: p.code, field: p.field || p.detail })
  return p.field ? t('cartoObjectProblemLine', { field: p.field, problem: label }) : label
}
