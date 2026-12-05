import type { AgentType, SourceCitation } from './sseClient';

export type Visibility = 'full' | 'technician' | 'commercial';

export interface AuthUser {
  session_token: string;
  user_id: string;
  company_id: string;
  company_name: string;
  first_name: string;
  last_name: string;
  email: string;
  job_title: string;
  visibility: Visibility;
}

export interface MachineItem {
  machineId: string;
  companyId: string;
  modelId: string;
  serialNumber: string;
  plantLocation: string;
  configurationProfile: string;
  modelCode?: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  agents?: AgentType[];
  sources?: SourceCitation[];
  denials?: { domain: string; message: string }[];
  isStreaming?: boolean;
  question?: string; // domanda a cui risponde: serve per "Riprova"
  error?: string; // risposta fallita, testo da mostrare
  stopped?: boolean; // interrotta dall'utente
  ttftMs?: number;
  totalMs?: number;
}

// evento del browser per installare la PWA (non ancora nei tipi DOM standard)
export interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

export const ROLE_LABEL: Record<Visibility, string> = {
  full: 'Accesso completo',
  technician: 'Tecnico',
  commercial: 'Commerciale',
};
