import { createContext, useContext } from 'react'

export type UserRole = 'admin' | 'member' | 'guest'

export interface AuthUser {
  uuid: string
  username: string
  email: string | null
  full_name: string | null
  role: UserRole
  disabled: boolean
  is_guest: boolean
  has_usable_password: boolean
}

export interface BootstrapStatus {
  requires_setup: boolean
  user_count: number
}

export interface LoginInput {
  username: string
  password: string
}

export interface BootstrapInput extends LoginInput {
  email?: string
  full_name?: string
}

export interface AuthContextValue {
  status: 'loading' | 'authenticated' | 'unauthenticated'
  user: AuthUser | null
  bootstrapStatus: BootstrapStatus | null
  isAdmin: boolean
  login: (input: LoginInput) => Promise<void>
  createBootstrapUser: (input: BootstrapInput) => Promise<void>
  loginAsGuest: () => Promise<void>
  logout: () => void
  refreshUser: () => Promise<void>
  replaceUser: (user: AuthUser) => void
}

export const AuthContext = createContext<AuthContextValue>({
  status: 'loading',
  user: null,
  bootstrapStatus: null,
  isAdmin: false,
  login: async () => {},
  createBootstrapUser: async () => {},
  loginAsGuest: async () => {},
  logout: () => {},
  refreshUser: async () => {},
  replaceUser: () => {},
})

export function useAuth() {
  return useContext(AuthContext)
}
