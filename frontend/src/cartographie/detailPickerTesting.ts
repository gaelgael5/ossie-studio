import { waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'

// Le champ « objet détaillé » est une liste filtrable (`DetailPicker`, Gael 12/12/2026) : ses
// options n'existent qu'une fois la liste ouverte. Vérifier une option absente sans l'ouvrir
// passerait toujours : ces aides ouvrent la liste d'abord.

/** Ouvre la liste du champ et la rend (ses options y sont cherchées). */
export async function openDetail(user: UserEvent, scope: HTMLElement, label: string): Promise<HTMLElement> {
  await user.click(within(scope).getByLabelText(label))
  return within(scope).getByRole('listbox')
}

/** Choisit l'objet `ref` (`type/CLÉ`) en filtrant sur sa clé, comme on le fait à l'écran. */
export async function chooseDetail(user: UserEvent, scope: HTMLElement, label: string, ref: string): Promise<void> {
  const key = ref.split('/').pop() ?? ref
  await user.click(within(scope).getByLabelText(label))
  await user.type(within(scope).getByRole('combobox'), key)
  const option = await waitFor(() => within(scope).getByRole('option', { name: new RegExp(`\\(${key}\\)$`) }))
  await user.click(option)
}
