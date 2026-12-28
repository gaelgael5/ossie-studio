import { useMemo } from 'react'
import { useFormEdits } from '../formEdits'
import type { FormEdits } from '../formEdits'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { parseModel } from './modelRules'
import type { Parsed, RefModel } from './modelRules'

// L'éditeur d'un modèle (YAML + réglages par propriété) : l'onglet Modèle d'un référentiel et
// le modèle des définitions (cause A de l'epic « Ne jamais perdre une saisie », ticket
// 05af6fbd). Les deux étaient remontés par une `key` calculée sur le contenu lu : une
// relecture effaçait la saisie, même celle qui suit « Enregistrer ». Ici, le modèle commun
// des formulaires (`useFormEdits`) à deux champs, le texte et les réglages.
//
// Le texte se compare par le modèle qu'il décrit : le serveur réécrit le YAML qu'il reçoit
// (ordre, guillemets, commentaires), ce n'est pas un changement venu d'ailleurs.

export interface ModelFields {
  text: string
  settings: Record<string, PropertySettings>
}

function sameModelText(a: string, b: string): boolean {
  if (a === b) return true
  const pa = parseModel(a)
  const pb = parseModel(b)
  return pa.ok && pb.ok && JSON.stringify(pa.model) === JSON.stringify(pb.model)
}

export interface ModelEdits {
  form: FormEdits<ModelFields>
  text: string
  parsed: Parsed
  settings: Record<string, PropertySettings>
  modelDirty: boolean
  settingsDirty: boolean
  /** Une modification existe : la garde de sortie et « Annuler » lisent ceci. */
  dirty: boolean
  /** Le modèle ou les réglages modifiés ont aussi changé sur le serveur : l'écran le signale. */
  changedElsewhere: boolean
}

/**
 * `yaml`, `saved` : le texte et le modèle lus ; `savedSettings` : les réglages lus. Rien n'est
 * recopié : une relecture se voit tant que le champ n'est pas modifié.
 */
export function useModelEdits(yaml: string, saved: RefModel, savedSettings: Record<string, PropertySettings>): ModelEdits {
  const server = useMemo(() => ({ text: yaml, settings: savedSettings }), [yaml, savedSettings])
  const form = useFormEdits<ModelFields>(server)
  const { text, settings } = form.values
  const parsed = useMemo(() => parseModel(text), [text])
  const modelDirty = parsed.ok ? JSON.stringify(parsed.model) !== JSON.stringify(saved) : text !== yaml
  const settingsDirty = form.edited('settings')
  const dirty = modelDirty || settingsDirty
  const changedElsewhere =
    dirty && form.changedElsewhere.some((field) => field !== 'text' || !sameModelText(form.base('text'), yaml))
  return { form, text, parsed, settings, modelDirty, settingsDirty, dirty, changedElsewhere }
}
