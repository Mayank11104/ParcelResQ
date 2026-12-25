# ParcelResQ Design System

**Design foundation:** ML.ai Infinite  
**Product:** ParcelResQ  
**Product type:** Logistics SaaS / AI-powered NDR recovery platform  
**Primary interfaces:** Operations Console, Recovery Management, Customer Conversation  
**Typography:** Host Grotesk  
**Accessibility target:** WCAG 2.2 AA

---

# 1. Context and Goals

## 1.1 Design Intent

Build a clean, modern, functional enterprise SaaS interface using the ML.ai visual language, with Host Grotesk typography, warm neutral surfaces, rich accent colors, compact information density, and consistent component behavior.

The design must support two primary experiences:

1. **Ops Console:** Dense operational information, shipment monitoring, analytics, recovery workflows, and human intervention.
2. **Customer Conversation:** A simple, approachable, WhatsApp-style messaging interface for resolving failed deliveries.

The interface should feel like one coherent product, not two independently designed applications.

## 1.2 Brand Characteristics

- Clean and functional.
- Minimal but expressive.
- Warm neutral backgrounds.
- Rich but controlled accent colors.
- Strong typographic hierarchy.
- Compact layouts for operational efficiency.
- Consistent spacing and component geometry.
- Subtle transitions instead of excessive animation.

## 1.3 Design Priorities

1. Information clarity.
2. Operational usability.
3. Consistency across pages.
4. Accessibility.
5. Responsive behavior.
6. Visual polish.

Do not sacrifice usability for decoration.

---

# 2. Design Tokens and Foundations

All components must use semantic design tokens.

Do not introduce arbitrary colors, font sizes, spacing, radii, or shadows.

## 2.1 Color Palette

### Base Surfaces

| Token | Value | Usage |
|---|---|---|
| `--bg-page` | `#F8F7F1` | Main application background |
| `--bg-panel` | `#EFEEE8` | Secondary panels |
| `--bg-chip` | `#E9E8E2` | Chips, badges, subtle surfaces |
| `--bg-card` | `#FFFFFF` | Cards and raised surfaces |
| `--bg-strong` | `#F1F0EB` | Selected and emphasized surfaces |
| `--bg-dark` | `#000000` | Dark emphasis surfaces |
| `--color-mint` | `#7FF8D2` | Primary brand accent |

### Text Colors

| Token | Value | Usage |
|---|---|---|
| `--text-primary` | `#111111` | Primary text on light surfaces |
| `--text-secondary` | `#66706D` | Secondary descriptions |
| `--text-tertiary` | `#6D7572` | Metadata and supporting text |
| `--text-inverse` | `#F4F3EE` | Text on dark surfaces |
| `--text-accent` | `#254B47` | Brand-accented text |
| `--text-accent-soft` | `#9CC2BB` | Supporting accent text on dark surfaces |

### Accent Colors

| Token | Value | Usage |
|---|---|---|
| `--color-mint` | `#7FF8D2` | Primary brand accent |
| `--color-coral` | `#FF8A6B` | Attention and secondary highlights |
| `--color-lilac` | `#C6B5FF` | AI and intelligence-related accents |
| `--color-butter` | `#FFE9B5` | Informational highlights |
| `--color-success` | `#34D399` | Confirmed success |
| `--color-warning` | `#FBBF24` | Pending or caution |
| `--color-error` | `#F87171` | Failure and destructive states |

### Border Colors

Use semantic neutral borders derived from the existing neutral palette.

| Token | Value | Usage |
|---|---|---|
| `--border-subtle` | `#E9E8E2` | Card borders |
| `--border-default` | `#D9D8D1` | Inputs and separators |
| `--border-strong` | `#66706D` | Emphasized boundaries |
| `--border-focus` | `#254B47` | Keyboard focus indicator |

### Semantic Status Mapping

| Status | Color token |
|---|---|
| Success / TMS confirmed | `--color-success` |
| Pending / awaiting response | `--color-warning` |
| Failed / rejected | `--color-error` |
| AI-generated / automated | `--color-lilac` |
| Customer interaction | `--color-mint` |
| Informational | `--color-butter` |

Status must never rely on color alone. Always include descriptive text or an accessible icon.

### Color Usage Rules

- Light surfaces must use dark readable text.
- Dark surfaces must use light readable text.
- Accent colors must not automatically become text colors.
- Use accent colors selectively.
- Do not apply every palette color to one dashboard.
- Use semantic status colors consistently.
- Verify WCAG 2.2 AA contrast for every foreground/background combination.

---

# 3. Typography System

## 3.1 Primary Typeface

**Host Grotesk**

Font stack:

`"Host Grotesk", "Host Grotesk Fallback", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif`

Host Grotesk is the only primary typeface.

Do not introduce Inter, Roboto, Poppins, Arial, or other competing typefaces.

If Host Grotesk is not installed or loaded, use the declared fallback stack.

## 3.2 Font Weights

| Weight | CSS value | Usage |
|---|---:|---|
| Regular | 400 | Body text and descriptions |
| Medium | 500 | Navigation, labels, metadata |
| Semibold | 600 | Headings, buttons, emphasis |
| Bold | 700 | Large display headings only when the font file supports it |

Prefer 400, 500, and 600. Do not synthesize unavailable font weights.

## 3.3 Typography Scale

| Token | Size | Usage |
|---|---:|---|
| `--font-xs` | 11px | Captions and compact metadata |
| `--font-sm` | 12px | Labels and secondary information |
| `--font-md` | 13px | Default body and dashboard text |
| `--font-base` | 14px | Standard interface text |
| `--font-lg` | 14.5px | Emphasized body text |
| `--font-xl` | 15px | Card headings |
| `--font-2xl` | 16px | Section headings |
| `--font-3xl` | 18px | Page section titles |
| `--font-4xl` | 21px | Page headings |
| `--font-display` | 32px | Landing or major display headings |
| `--font-hero` | 56px | Marketing hero only |

The dashboard must prioritize compact typography. Do not use marketing hero sizes inside operational tables.

## 3.4 Line Heights

| Token | Value | Usage |
|---|---:|---|
| `--line-tight` | 1.15 | Display headings |
| `--line-heading` | 1.35 | Headings |
| `--line-body` | 1.5 | Body content |
| `--line-compact` | 1.35 | Tables and compact lists |

## 3.5 Typography Rules

- Page headings must use semibold weight.
- Body text must use regular weight.
- Navigation labels should use medium weight.
- Buttons should use medium or semibold weight.
- Metadata should use regular or medium weight.
- Avoid excessive font-weight variation.
- Use sentence case.
- Use uppercase only for short technical acronyms.

---

# 4. Spacing System

Use the ML.ai spacing scale.

| Token | Value |
|---|---:|
| `--space-1` | 2px |
| `--space-2` | 3px |
| `--space-3` | 4px |
| `--space-4` | 6px |
| `--space-5` | 7px |
| `--space-6` | 8px |
| `--space-7` | 10px |
| `--space-8` | 11px |
| `--space-9` | 12px |
| `--space-10` | 14px |
| `--space-11` | 16px |
| `--space-12` | 18px |
| `--space-13` | 20px |
| `--space-14` | 24px |
| `--space-15` | 32px |
| `--space-16` | 40px |
| `--space-17` | 48px |
| `--space-18` | 64px |
| `--space-19` | 80px |

Rules:

- Component spacing must reference these tokens.
- Dashboard layouts should use compact spacing.
- Major sections should have consistent vertical separation.
- Forms should maintain consistent label-to-input spacing.
- Dense tables must remain readable.
- Do not introduce arbitrary spacing values.

---

# 5. Radius and Shape System

| Token | Value |
|---|---:|
| `--radius-xs` | 3px |
| `--radius-sm` | 4px |
| `--radius-md` | 5px |
| `--radius-lg` | 6px |
| `--radius-xl` | 8px |
| `--radius-2xl` | 12px |
| `--radius-3xl` | 16px |
| `--radius-pill` | 999px |

Usage:

- Inputs: `--radius-md`
- Buttons: `--radius-md`
- Cards: `--radius-lg`
- Dialogs: `--radius-2xl`
- Badges: `--radius-pill`
- Avatars: `--radius-pill`

Do not use inconsistent radii for visually equivalent components.

---

# 6. Shadows and Elevation

Use elevation sparingly.

| Token | Usage |
|---|---|
| `--shadow-none` | Default flat surfaces |
| `--shadow-sm` | Floating menus and subtle overlays |
| `--shadow-panel` | Dialogs and elevated panels |

Shadow treatment must remain subtle.

Prefer borders and surface contrast over heavy shadows.

---

# 7. Motion System

| Token | Duration |
|---|---:|
| `--motion-instant` | 120ms |
| `--motion-fast` | 200ms |
| `--motion-normal` | 400ms |

Usage:

- Hover feedback: instant.
- Button and input transitions: instant.
- Menu opening: fast.
- Dialog transitions: fast.
- Page-level transitions: normal.

Animations must not delay user actions.

Respect `prefers-reduced-motion`.

---

# 8. Application Layout

## 8.1 Main Ops Console

The application must use a consistent dashboard shell.

### Anatomy

1. Sidebar navigation.
2. Top header.
3. Breadcrumbs or page context.
4. Main content region.
5. Optional contextual panel.

### Sidebar Navigation

Recommended sections:

- Overview
- NDR Management
- Conversations
- Recovery Management
- Operations Monitor
- Analytics
- Settings

Rules:

- Use icons with readable labels.
- Active navigation must be visually distinct.
- Sidebar must collapse on smaller screens.
- Navigation must support keyboard interaction.
- Tooltips must not be the only source of navigation information.

## 8.2 Customer Chat Layout

The customer chat interface must be visually separate from the dashboard shell.

It should feel familiar, simple, and approachable.

Required elements:

- Conversation header.
- Shipment context.
- Message history.
- Incoming message bubbles.
- Outgoing message bubbles.
- Interactive response choices.
- Message composer.
- Delivery and processing status.
- Accessible error feedback.

Do not expose internal operation IDs, API keys, or internal technical errors to customers.

---

# 9. Component-Level Rules

Every interactive component must define:

- Default
- Hover
- Focus-visible
- Active
- Disabled
- Loading
- Error
- Empty where applicable

## 9.1 Buttons

Variants:

- Primary
- Secondary
- Outline
- Ghost
- Destructive

Rules:

- Primary actions must be visually prominent.
- Destructive actions must require appropriate confirmation.
- Loading state must prevent duplicate submission.
- Disabled state must remain readable.
- Icon-only buttons must have accessible labels.

Keyboard: Tab to focus, Enter or Space to activate.

Pointer: Click to activate.

Touch: Provide a sufficiently large touch target.

## 9.2 Cards

Variants:

- Standard
- Metric
- Interactive
- Status
- Information

Rules:

- Cards must have consistent internal spacing.
- Interactive cards must expose clear interaction cues.
- Avoid excessive nested cards.
- Long content must wrap or truncate with an accessible alternative.
- Empty states must explain what is missing.

## 9.3 Tables

Use tables for operational records.

Required behavior:

- Sortable columns where relevant.
- Search and filtering.
- Pagination.
- Loading skeleton.
- Empty state.
- Error state.
- Responsive overflow handling.
- Row selection where required.

Do not hide important operational information on mobile without an alternative access path.

## 9.4 Status Badges

Use semantic colors.

Examples:

- Open
- Contacted
- Awaiting customer
- Reattempt scheduled
- Prepaid pending
- TMS confirmed
- Failed
- Unknown pending reconciliation
- Opted out
- RTO confirmed

A badge must not imply physical delivery when only a TMS action has been confirmed.

## 9.5 Inputs and Forms

Inputs must include:

- Visible labels.
- Clear validation.
- Error messages.
- Disabled states.
- Loading states where applicable.
- Keyboard support.
- Accessible descriptions.

Never rely only on placeholder text for labels.

## 9.6 Conversation Components

Message anatomy:

- Sender identity.
- Message content.
- Timestamp.
- Delivery or processing state.
- Optional attachment or action.

Variants:

- Customer message.
- AI message.
- System event.
- Operator message.

System events must look different from conversational messages.

Long messages must wrap naturally.

Message history must preserve chronological order.

New messages must be announced through an accessible live region without repeatedly announcing the entire conversation.

## 9.7 Navigation and Menus

- Active states must be clear.
- Focus must remain visible.
- Escape must close dismissible menus.
- Arrow-key behavior must follow the chosen menu pattern.
- Mobile navigation must remain keyboard accessible.

---

# 10. Responsive Behavior

Design mobile-first while optimizing the main Ops Console for desktop.

### Small screens

- Collapse the sidebar.
- Stack metric cards.
- Use responsive table containers or dedicated record cards.
- Keep primary actions accessible.
- Conversation composer must remain usable.
- Prevent horizontal page overflow.

### Medium screens

- Use adaptive grid layouts.
- Preserve readable table columns.
- Allow contextual panels to collapse.

### Large screens

- Use the full dashboard shell.
- Support dense operational tables.
- Use multi-column layouts where they improve information scanning.
- Avoid unnecessarily wide text blocks.

Every page must be tested at the smallest and largest supported breakpoints.

---

# 11. Accessibility Requirements

Target WCAG 2.2 AA.

## Keyboard

- All interactive elements must be reachable by keyboard.
- Focus order must match visual and logical order.
- Focus indicators must remain visible.
- Escape must close dismissible overlays.
- Enter and Space must activate appropriate controls.
- Arrow keys must work in composite widgets where expected.

## Contrast

- Normal text must meet 4.5:1 contrast.
- Large text must meet 3:1 contrast.
- Meaningful UI boundaries and focus indicators must meet applicable 3:1 contrast requirements.
- Color must never be the only way to communicate status.

## Screen Readers

- Use semantic HTML.
- Buttons must have meaningful accessible names.
- Inputs must have associated labels.
- Tables must have proper headers.
- Dynamic updates must use appropriate live regions.
- Dialogs must manage focus correctly.
- Icon-only controls must have accessible labels.

## Acceptance Criteria

A component passes only if:

1. It is usable without a mouse.
2. Focus is visible.
3. Labels are announced correctly.
4. Text contrast passes automated checks.
5. Errors are programmatically associated with inputs.
6. Loading and success states are communicated accessibly.
7. Responsive layouts do not hide required actions.

---

# 12. Content and Tone Standards

Voice:

- Concise.
- Confident.
- Clear.
- Professional.
- Operationally precise.

Use sentence case.

### Good examples

- "Reattempt scheduled"
- "Waiting for customer response"
- "TMS confirmation pending"
- "Assign to operator"
- "View shipment details"
- "Customer opted out"

### Avoid

- "Awesome!!!"
- "Something went wrong"
- "Click here"
- "Success" when only a request was accepted.
- "Delivered" when only a reattempt was scheduled.

Customer-facing language must be polite and understandable.

Internal technical errors must never be exposed directly to customers.

---

# 13. Anti-Patterns and Prohibited Implementations

Do not:

1. Introduce unrelated fonts.
2. Introduce arbitrary colors or spacing values.
3. Mix inconsistent border radii.
4. Use low-contrast metadata.
5. Hide focus indicators.
6. Use excessive gradients.
7. Add unnecessary glassmorphism.
8. Use oversized dashboard typography.
9. Fill every page with decorative cards.
10. Use fake analytics or misleading metrics.
11. Show a recovery action as successful before TMS confirmation.
12. Confuse customer acceptance with actual delivery.
13. Display raw customer PII unnecessarily.
14. Build inaccessible icon-only navigation.
15. Use placeholder text instead of labels.
16. Nest interactive controls.
17. Use animation that blocks operational actions.
18. Make the chat interface look like an unrelated application.

---

# 14. Implementation Guidance

## 14.1 Technology

- Next.js App Router.
- React.
- TypeScript.
- Tailwind CSS v4.
- CSS custom properties for design tokens.

## 14.2 Token Architecture

Define tokens centrally.

Recommended files:

```text
frontend/
├── app/
│   └── globals.css
├── components/
│   ├── ui/
│   ├── layout/
│   └── shared/
├── features/
└── lib/
```

Keep the token definitions in `globals.css` or a dedicated imported token stylesheet.

Use Tailwind utilities backed by the semantic CSS variables.

Do not scatter raw color values throughout component files.

## 14.3 Font Loading

Load Host Grotesk locally using Next.js font support when licensed font files are available.

Use the available font weights explicitly.

If font files are not available, use the declared fallback stack and report the missing font asset. Do not silently substitute another brand font.

## 14.4 Component Consistency

Build reusable components before duplicating UI patterns.

Shared components should include:

- Button
- Input
- Badge
- Card
- Dialog
- Dropdown
- Table
- Tabs
- Tooltip
- Sidebar
- Page header
- Empty state
- Loading state
- Error state
- Message bubble
- Conversation composer

---

# 15. QA Checklist

## Foundations

- [ ] Host Grotesk loaded correctly.
- [ ] Font weights render correctly.
- [ ] Semantic colors are centralized.
- [ ] Spacing uses defined tokens.
- [ ] Radius values use defined tokens.
- [ ] Motion respects reduced-motion preferences.

## Components

- [ ] Default state verified.
- [ ] Hover state verified.
- [ ] Focus-visible state verified.
- [ ] Active state verified.
- [ ] Disabled state verified.
- [ ] Loading state verified.
- [ ] Error state verified.
- [ ] Empty state verified where applicable.

## Accessibility

- [ ] Keyboard navigation works.
- [ ] Focus indicators are visible.
- [ ] Contrast requirements pass.
- [ ] ARIA labels are correct.
- [ ] Screen-reader announcements work.
- [ ] Forms expose validation errors.

## Responsive

- [ ] Small viewport tested.
- [ ] Medium viewport tested.
- [ ] Large viewport tested.
- [ ] No unintended horizontal page overflow.
- [ ] Tables remain usable.
- [ ] Conversation composer remains accessible.

## Product Integrity

- [ ] Ops Console uses real backend data.
- [ ] Customer conversations use persisted messages.
- [ ] Recovery status reflects authoritative TMS outcomes.
- [ ] No fake delivery-success metrics.
- [ ] No raw API secrets exposed.
- [ ] No unnecessary customer PII exposed.

---

# 16. Final Design Rule

ParcelResQ must consistently follow the ML.ai visual language:

**Host Grotesk + warm neutral surfaces + controlled accent colors + compact operational layouts + accessible interactions.**

Consistency must take priority over one-off visual creativity.

All new pages and components must follow this design system unless an explicit design-system revision is approved.