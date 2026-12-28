import type { ReactElement } from 'react'
import { act, render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider, createMemoryRouter } from 'react-router'

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : l'écran est monté
// sous un routeur de données, seul à porter la garde de navigation (`useBlocker`), à côté
// d'une autre page vers laquelle partir.

export const ELSEWHERE = 'Une autre page'

export function renderUnderDataRouter(page: ReactElement, at = '/') {
  const router = createMemoryRouter(
    [
      { path: '/', element: page },
      { path: '/ailleurs', element: <p>{ELSEWHERE}</p> },
    ],
    { initialEntries: [at] },
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return {
    router,
    /** Changer de page, comme un lien du menu (ou aller à `to`). */
    leave: (to = '/ailleurs') =>
      act(async () => {
        void router.navigate(to)
      }),
  }
}
