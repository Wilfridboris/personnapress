import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { ClientListItem } from "@/lib/types";

interface ClientStore {
  clients: ClientListItem[];
  activeClientId: string | null;
  isInitialized: boolean;
  /** The Client list could not be loaded, so "no client" is not known. */
  loadFailed: boolean;
  planAtLimit: boolean;
  clientLimit: number;
  planTier: string;
  setClients: (clients: ClientListItem[]) => void;
  setActiveClientId: (id: string) => void;
  setInitialized: () => void;
  setLoadFailed: (failed: boolean) => void;
  setPlanInfo: (planAtLimit: boolean, planTier: string, clientLimit: number) => void;
  addClient: (client: ClientListItem) => void;
  updateClient: (id: string, data: Partial<ClientListItem>) => void;
  updateClientName: (id: string, name: string) => void;
  removeClient: (id: string) => void;
}

export const useClientStore = create<ClientStore>()(
  persist(
    (set) => ({
      clients: [],
      activeClientId: null,
      isInitialized: false,
      loadFailed: false,
      planAtLimit: false,
      clientLimit: 0,
      planTier: "",
      setClients: (clients) => set({ clients }),
      setActiveClientId: (id) => set({ activeClientId: id }),
      setInitialized: () => set({ isInitialized: true }),
      setLoadFailed: (failed) => set({ loadFailed: failed }),
      setPlanInfo: (planAtLimit, planTier, clientLimit) => set({ planAtLimit, planTier, clientLimit }),
      addClient: (client) =>
        set((state) => ({ clients: [...state.clients, client] })),
      updateClient: (id, data) =>
        set((state) => ({
          clients: state.clients.map((c) => (c.id === id ? { ...c, ...data } : c)),
        })),
      updateClientName: (id, name) =>
        set((state) => ({
          clients: state.clients.map((c) => (c.id === id ? { ...c, name } : c)),
        })),
      removeClient: (id) =>
        set((state) => {
          const remaining = state.clients.filter((c) => c.id !== id);
          const activeClientId =
            state.activeClientId === id
              ? (remaining[0]?.id ?? null)
              : state.activeClientId;
          return { clients: remaining, activeClientId };
        }),
    }),
    {
      name: "personapress-active-client",
      partialize: (state) => ({ activeClientId: state.activeClientId }),
    }
  )
);
