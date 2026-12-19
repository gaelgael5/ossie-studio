import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import type { ExposureNaming } from "../apiClient";
import { collectedFile } from "../pages/RawContractPage";
import { ExposurePanel } from "./Exposure";

// Gael, 19/12/2026 : le domaine de la source est présélectionné à l'exposition ; un domaine
// qui n'est plus connu ne l'est pas. Exemples inventés : une boutique en ligne.

const SPACE = "/api/spaces/s1/branches/b1";
const BASE = `${SPACE}/contrats`;
const FILE = "paniers.openapi.yaml";
const DOMAINS = [
  { slug: "catalogue", label: "Catalogue", contracts: 0 },
  { slug: "ventes", label: "Ventes", contracts: 0 },
];

function setup(sourceDomain: string) {
  const posted: Record<string, unknown>[] = [];
  const naming: ExposureNaming = {
    name: "PANIERS",
    key: "PANIERS",
    by_rule: true,
    existing: null,
    source_domain: sourceDomain,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      let body: unknown = {};
      if (url === "/api/session")
        body = {
          authenticated: true,
          capabilities: ["contrats:read", "contrats:write"],
        };
      else if (url.startsWith(`${BASE}/expositions`)) body = { exposures: [] };
      else if (url.startsWith(`${BASE}/exposer/nom-propose`))
        body = { name: "v1", format: "openapi" };
      else if (url.startsWith(`${BASE}/exposer/proposition`)) body = naming;
      else if (url === `${BASE}/exposer` && init?.method === "POST")
        posted.push(JSON.parse(String(init.body)));
      else if (url === BASE)
        body = { contracts: [], problems: [], formats: [], domains: DOMAINS };
      return Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(JSON.stringify(body)),
      });
    }),
  );
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <ExposurePanel
          spaceId="s1"
          branchId="b1"
          source="boutique"
          path={FILE}
          target={{
            kind: "version",
            format: "openapi",
            title: "Paniers",
            file: collectedFile(FILE),
          }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return posted;
}

async function open() {
  await userEvent.click(
    await screen.findByRole("button", { name: "Exposer…" }),
  );
  return screen.getByRole("dialog", { name: "Exposer ce contrat" });
}

afterEach(() => vi.unstubAllGlobals());

describe("Exposer : domaine repris de la source", () => {
  it("présélectionné et envoyé pour un nouveau contrat", async () => {
    const posted = setup("ventes");
    const dialog = await open();
    const domain = within(dialog).getByRole("combobox", { name: "Domaine" });
    await waitFor(() => expect(domain).toHaveValue("ventes"));
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Exposer" }),
    );
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ create: true, domain: "ventes" });
  });

  it("un domaine inconnu n’est pas présélectionné", async () => {
    setup("disparu");
    const dialog = await open();
    const domain = within(dialog).getByRole("combobox", { name: "Domaine" });
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "Exposer" }),
      ).toBeInTheDocument(),
    );
    expect(domain).toHaveValue("");
  });
});
