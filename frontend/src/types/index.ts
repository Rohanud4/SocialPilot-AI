export type Row = Record<string, any>;
export type Workspace = {
  admin: boolean;
  user: string;
  demo: boolean;
  provider: string;
  settings: Row;
  channels?: Row[];
  connections?: Row;
  accounts: Row[];
  products: Row[];
  departments: Row[];
  threads: Row[];
  leads: Row[];
  comments: Row[];
  posts: Row[];
  activity: Row[];
  notifications: Row[];
};
export type Props = {
  data: Workspace;
  go: (name: string) => void;
  run: (task: () => Promise<any>, message?: string) => Promise<any>;
  busy: boolean;
  search: string;
};
