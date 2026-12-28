import type { ComponentType } from 'react'

/* Where the page gets everything from. Another build may put its own file in the place of this one. */

export const send = (path: string, options: RequestInit) => fetch('/api/v2/' + path, options)
/** The address of a file for a link or a frame. */
export const fileUrl = (path: string) => '/api/v2/' + path
/** Where the reader of PDFs, the editor and the formulas are taken from. */
export const statics = '/static/'
/** People sign in here and Notion is a real one. */
export const real = true
/** A line above every page. */
export const Notice: ComponentType | null = null
