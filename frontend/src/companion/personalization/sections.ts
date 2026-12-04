import type { CompanionPersonalization, CompanionPersonalizationInput } from '../../apiClient'

// Page « Personnalisation du compagnon » (ticket 89ec7140) : une section par sujet, un
// composant par section. Chaque section lit ce que le serveur a rendu (`data`), montre
// le brouillon en cours (`draft`) et y écrit ses champs (`onChange`) ; la page tient le
// brouillon et l'enregistre d'un seul appel.
//
// Ajouter une section (tickets suivants de l'epic : skills cochées, MCP activés) :
//  1. ses champs dans `CompanionPersonalization` et `CompanionPersonalizationInput`
//     (apiClient.ts), et leur valeur de départ dans `draftOf` ;
//  2. son composant, à côté de `RoleSection` et `PersonalInstructionsSection` ;
//  3. une ligne dans `SECTIONS` (CompanionPersonalizationPage.tsx).
// Une section qui n'a rien à montrer ne rend rien : la page n'affiche ni section vide
// ni section « à venir ».

/** Le brouillon a la forme de l'appel d'enregistrement, tous champs présents. */
export type PersonalizationDraft = Required<CompanionPersonalizationInput>

export function draftOf(data: CompanionPersonalization): PersonalizationDraft {
  return {
    role_id: data.role_id,
    personal_instructions: data.personal_instructions,
    // Skills cochées (ticket e79a0079).
    skill_ids: data.skill_ids ?? [],
  }
}

export interface SectionProps {
  data: CompanionPersonalization
  draft: PersonalizationDraft
  onChange: (patch: Partial<PersonalizationDraft>) => void
}
