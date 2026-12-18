// Les tests du plein écran de travail, communs aux pages d'une séquence, d'un processus et
// d'une décision : la même présentation que la page d'un modèle (Gael, 18/12/2026), vérifiée
// une seule fois plutôt que recopiée dans chaque fichier de test.
import { act, cleanup, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

function press(init: KeyboardEventInit, target: EventTarget = document.body) {
  act(() => void target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, composed: true, ...init })))
}

/** `setup` monte la page avec le droit d'écrire ; `opened` attend l'éditeur ouvert. */
export function describeWorkStretch(page: string, toolbarName: string, back: string, setup: () => unknown, opened: () => Promise<unknown>) {
  describe(`Cartographie — plein écran de travail sur ${page} (Gael, 18/12/2026)`, () => {
    it('le bouton et Alt + ↵ entrent et sortent, Échap sort ; les boutons sont des icônes nommées', async () => {
      const user = userEvent.setup()
      setup()
      await opened()
      const toolbar = screen.getByRole('toolbar', { name: toolbarName })
      expect(within(toolbar).getByRole('link', { name: back })).toBeInTheDocument()
      expect(within(toolbar).getByRole('button', { name: 'Enregistrer' })).toBeInTheDocument()
      const main = document.querySelector('.carto-model-page')!
      expect(main).not.toHaveClass('carto-model-page-stretched')
      await user.click(screen.getByRole('button', { name: 'Plein écran de travail' }))
      expect(main).toHaveClass('carto-model-page-stretched')
      expect(document.documentElement).toHaveClass('work-stretched')
      const leave = screen.getByRole('button', { name: 'Quitter le plein écran de travail' })
      expect(leave).toHaveAttribute('aria-pressed', 'true')
      await user.click(leave)
      expect(main).not.toHaveClass('carto-model-page-stretched')
      expect(document.documentElement).not.toHaveClass('work-stretched')
      press({ altKey: true, code: 'Enter', key: 'Enter' })
      expect(main).toHaveClass('carto-model-page-stretched')
      press({ key: 'Escape', code: 'Escape' })
      expect(main).not.toHaveClass('carto-model-page-stretched')
    })

    it('Alt + K ouvre la liste des raccourcis, visible dans le mode ; quitter la page dans le mode rend le défilement', async () => {
      setup()
      await opened()
      press({ altKey: true, code: 'Enter', key: 'Enter' })
      expect(document.documentElement).toHaveClass('work-stretched')
      // Mise en page CSS, pas l'API Fullscreen : la fenêtre est dans la page, donc visible.
      press({ altKey: true, code: 'KeyK', key: '≈' })
      const dialog = await screen.findByRole('dialog', { name: 'Raccourcis clavier' })
      expect(document.querySelector('.carto-model-page')).toContainElement(dialog)
      cleanup()
      expect(document.documentElement).not.toHaveClass('work-stretched')
    })
  })
}
