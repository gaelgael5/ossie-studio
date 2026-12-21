import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider, createBrowserRouter } from 'react-router-dom'
import './i18n'
import './styles.css'
import { App } from './App'
import { onRightsChanged } from './apiClient'
import { onAutoMerged } from './draftView'
import { onPreloadError } from './preloadReload'
import { SPACE_ME_KEY } from './spaceCapabilities'

const queryClient = new QueryClient()
// Profils, équipes, comptes ou droits d'un espace modifiés (ticket 86c29891) : les boutons
// d'écriture des écrans d'un espace suivent `/me` et `/kind-rights`, relus ici ; la session
// aussi, dont le menu tire ses entrées. Le changement d'espace, lui, change la clé de lecture.
onRightsChanged(() => {
  void queryClient.invalidateQueries({ queryKey: [SPACE_ME_KEY] })
  void queryClient.invalidateQueries({ queryKey: ['kind-rights'] })
  void queryClient.invalidateQueries({ queryKey: ['session'] })
})
window.addEventListener('vite:preloadError', (event) => onPreloadError(event))
// Première modification en vue « Publiée » ou « Brouillon » : la vue repasse en
// « Fusionnée » (bug a512d8c3) ; les écrans se relisent dans cette vue, comme
// lorsqu'on la choisit dans le menu (hors lecture du brouillon lui-même).
onAutoMerged(() => {
  void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'draft' })
})
// Routeur de données (et non BrowserRouter) : il permet d'intercepter une sortie
// d'écran avec des modifications non enregistrées (useBlocker, bug 5a6b0213).
// Les routes restent déclarées dans App (<Routes>), sous une route attrape-tout.
// Drapeaux `future` : comportements de react-router 7 adoptés avant la montée.
const router = createBrowserRouter([{ path: '*', element: <App /> }], {
  future: {
    v7_relativeSplatPath: true,
    v7_fetcherPersist: true,
    v7_normalizeFormMethod: true,
    v7_partialHydration: true,
    v7_skipActionErrorRevalidation: true,
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} future={{ v7_startTransition: true }} />
    </QueryClientProvider>
  </StrictMode>,
)
