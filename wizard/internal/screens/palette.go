package screens

import (
	"image/color"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/theme"
)

// palette is the wizard's theme: the base theme with the design system's
// tokens (the redesign's D1) on Fyne's colour names, and the wizard's own
// names for what Fyne has none for. The state colours read as text on
// both grounds: Fyne's green, amber and red are too light on white (green
// is about 1.7:1), so on a light ground they are darker shades of the
// same hues, each at least 4.5:1 against it (WCAG AA).
type palette struct{ fyne.Theme }

// Theme wraps base with the wizard's tokens.
func Theme(base fyne.Theme) fyne.Theme { return palette{base} }

// The wizard's own colour names.
const (
	colorCard      fyne.ThemeColorName = "wizCard"      // a card's fill
	colorChoice    fyne.ThemeColorName = "wizChoice"    // a radio card's fill
	colorDrop      fyne.ThemeColorName = "wizDrop"      // the drop zone's fill
	colorRing      fyne.ThemeColorName = "wizRing"      // a card's hairline ring
	colorTile      fyne.ThemeColorName = "wizTile"      // the header's icon tile
	colorTileOff   fyne.ThemeColorName = "wizTileOff"   // a section tile not chosen
	colorOKFill    fyne.ThemeColorName = "wizOKFill"    // the pills' fills and inks
	colorOKInk     fyne.ThemeColorName = "wizOKInk"     //
	colorWarnFill  fyne.ThemeColorName = "wizWarnFill"  //
	colorWarnInk   fyne.ThemeColorName = "wizWarnInk"   //
	colorBadFill   fyne.ThemeColorName = "wizBadFill"   //
	colorBadInk    fyne.ThemeColorName = "wizBadInk"    //
	colorRunTint   fyne.ThemeColorName = "wizRunTint"   // the running build row
	colorFailTint  fyne.ThemeColorName = "wizFailTint"  // the failed build row
	colorNotice    fyne.ThemeColorName = "wizNotice"    // the setup step's fill
	colorNoticeRim fyne.ThemeColorName = "wizNoticeRim" // and its ring
	colorPre       fyne.ThemeColorName = "wizPre"       // what the build said
	colorRule      fyne.ThemeColorName = "wizRule"      // header and footer rules
	// colorMoveOn is the footer's Next button's fill, under every label
	// it takes (Start, Next, Build, Quit): the user's second blue, darker
	// than the primary every other control and link keeps (2026-11-10,
	// D6).
	colorMoveOn      fyne.ThemeColorName = "wizMoveOn"
	colorMoveOnHover fyne.ThemeColorName = "wizMoveOnHover"
)

// The wizard's own sizes: the sub-lines and statuses, a page's heading
// and Welcome's.
const (
	sizeSmall       fyne.ThemeSizeName = "wizSmall"
	sizeHeading     fyne.ThemeSizeName = "wizHeading"
	sizeHeadingBig  fyne.ThemeSizeName = "wizHeadingBig"
	sizeCardTitle   fyne.ThemeSizeName = "wizCardTitle"
	sizeSectionText fyne.ThemeSizeName = "wizSection"
)

func rgb(v uint32) color.NRGBA {
	return color.NRGBA{R: uint8(v >> 16), G: uint8(v >> 8), B: uint8(v), A: 0xff}
}

func rgba(v uint32, a uint8) color.NRGBA {
	c := rgb(v)
	c.A = a
	return c
}

// darkTokens and lightTokens are the design system's tokens.json by
// name; a name in neither is the base theme's.
var darkTokens = map[fyne.ThemeColorName]color.NRGBA{
	theme.ColorNameBackground:      rgb(0x171718),
	theme.ColorNameForeground:      rgb(0xf0efec),
	theme.ColorNamePlaceHolder:     rgb(0xc3c2b7),
	theme.ColorNameHyperlink:       rgb(0x86b6ef),
	theme.ColorNamePrimary:         rgb(0x296ff6),
	theme.ColorNameButton:          rgb(0x28292e),
	theme.ColorNameInputBackground: rgb(0x202023),
	theme.ColorNameInputBorder:     rgb(0x39393a),
	theme.ColorNameSeparator:       rgba(0xffffff, 0x1a),
	theme.ColorNameSuccess:         rgb(0x43f436),
	theme.ColorNameWarning:         rgb(0xff9800),
	theme.ColorNameError:           rgb(0xf44336),
	// A step above the card, so a tip over a card reads by more than
	// its rim; the dialogs share it.
	theme.ColorNameOverlayBackground: rgb(0x2a2a2e),
	theme.ColorNameMenuBackground:    rgb(0x202023),
	colorCard:                        rgb(0x202023),
	colorChoice:                      rgb(0x1d1d20),
	colorDrop:                        rgb(0x1c1c1f),
	colorRing:                        rgba(0xffffff, 0x1a),
	colorTile:                        rgb(0x1e4d6b),
	colorTileOff:                     rgb(0x33343a),
	colorOKFill:                      rgb(0x16301c),
	colorOKInk:                       rgb(0x8fdc9c),
	colorWarnFill:                    rgb(0x3a2a10),
	colorWarnInk:                     rgb(0xf2c46d),
	colorBadFill:                     rgb(0x3d1716),
	colorBadInk:                      rgb(0xf3a09e),
	colorRunTint:                     rgba(0x296ff6, 0x1a),
	colorFailTint:                    rgba(0xf44336, 0x14),
	colorNotice:                      rgba(0xff9800, 0x2a),
	colorNoticeRim:                   rgba(0xff9800, 0x59),
	colorPre:                         rgb(0x121213),
	colorRule:                        rgba(0xffffff, 0x14),
	colorMoveOn:                      rgb(0x1c5cab),
	colorMoveOnHover:                 rgb(0x2367bd),
}

var lightTokens = map[fyne.ThemeColorName]color.NRGBA{
	theme.ColorNameBackground: rgb(0xffffff),
	// The tip's box and the menus, named as dark's are: Fyne's own
	// would follow its theme, not this one.
	theme.ColorNameOverlayBackground: rgb(0xffffff),
	theme.ColorNameMenuBackground:    rgb(0xffffff),
	theme.ColorNameForeground:        rgb(0x0b0b0b),
	theme.ColorNamePlaceHolder:       rgb(0x52514e),
	theme.ColorNameHyperlink:         rgb(0x296ff6), // 4.47:1 on white, D6
	theme.ColorNamePrimary:           rgb(0x296ff6),
	theme.ColorNameButton:            rgb(0xececea),
	theme.ColorNameInputBackground:   rgb(0xf4f4f2),
	theme.ColorNameInputBorder:       rgb(0xd6d6d2),
	theme.ColorNameSeparator:         rgba(0x0b0b0b, 0x1c),
	theme.ColorNameSuccess:           rgb(0x1b7a30),
	theme.ColorNameWarning:           rgb(0x9a5600),
	theme.ColorNameError:             rgb(0xc62828),
	colorCard:                        rgb(0xf6f6f4),
	colorChoice:                      rgb(0xf9f9f7),
	colorDrop:                        rgb(0xf7f7f5),
	colorRing:                        rgba(0x0b0b0b, 0x1c),
	colorTile:                        rgb(0x1e4d6b),
	colorTileOff:                     rgb(0xdcdcd8),
	colorOKFill:                      rgb(0xe3f1e6),
	colorOKInk:                       rgb(0x0d5e1c),
	colorWarnFill:                    rgb(0xfbecd6),
	colorWarnInk:                     rgb(0x7a4500),
	colorBadFill:                     rgb(0xfbe1df),
	colorBadInk:                      rgb(0x8c1d1b),
	colorRunTint:                     rgba(0x296ff6, 0x14),
	colorFailTint:                    rgba(0xf44336, 0x12),
	colorNotice:                      rgba(0x9a5600, 0x2a),
	colorNoticeRim:                   rgba(0x9a5600, 0x59),
	colorPre:                         rgb(0xf1f1ef),
	colorRule:                        rgba(0x0b0b0b, 0x14),
	colorMoveOn:                      rgb(0x1c5cab),
	colorMoveOnHover:                 rgb(0x2367bd),
}

func (p palette) Color(n fyne.ThemeColorName, v fyne.ThemeVariant) color.Color {
	tokens := darkTokens
	if isLight(p.Theme.Color(theme.ColorNameBackground, v)) {
		tokens = lightTokens
	}
	if c, ok := tokens[n]; ok {
		return c
	}
	return p.Theme.Color(n, v)
}

func (p palette) Size(n fyne.ThemeSizeName) float32 {
	switch n {
	case sizeSmall:
		return 13
	case sizeHeading:
		return 22
	case sizeHeadingBig:
		return 26
	case sizeCardTitle:
		return 15
	case sizeSectionText:
		return 18
	case theme.SizeNameInputRadius, theme.SizeNameSelectionRadius:
		return 5
	}
	return p.Theme.Size(n)
}

// isLight decides by the background itself rather than the variant: the
// fixed light and dark themes ignore the variant they are asked for.
func isLight(c color.Color) bool {
	r, g, b, _ := c.RGBA()
	return (299*r+587*g+114*b)/1000 > 0x8000
}

// moveOnTheme is the moving-on button's theme (D2): Fyne fills a
// high-importance button with the primary, so this one answers the
// primary with the darker blue and its text with white. Everything else
// is the app's theme, read on each call so light and dark follow.
type moveOnTheme struct{}

func (moveOnTheme) base() fyne.Theme { return fyne.CurrentApp().Settings().Theme() }

func (m moveOnTheme) Color(n fyne.ThemeColorName, v fyne.ThemeVariant) color.Color {
	b := m.base()
	switch n {
	case theme.ColorNamePrimary:
		return b.Color(colorMoveOn, v)
	case theme.ColorNameForegroundOnPrimary:
		return color.White
	case theme.ColorNameHover:
		return rgba(0xffffff, 0x18)
	case theme.ColorNameDisabledButton:
		if isLight(b.Color(theme.ColorNameBackground, v)) {
			return rgb(0xe4e4e1)
		}
		return rgb(0x26262a)
	case theme.ColorNameDisabled:
		if isLight(b.Color(theme.ColorNameBackground, v)) {
			return rgb(0x8a8984)
		}
		return rgb(0x8f8e88)
	}
	return b.Color(n, v)
}

func (m moveOnTheme) Font(s fyne.TextStyle) fyne.Resource     { return m.base().Font(s) }
func (m moveOnTheme) Icon(n fyne.ThemeIconName) fyne.Resource { return m.base().Icon(n) }
func (m moveOnTheme) Size(n fyne.ThemeSizeName) float32       { return m.base().Size(n) }

// stateColor is the colour of a row's icon and status: the icon and the
// words carry the state too, so colour is never the only cue.
func stateColor(s rowState) fyne.ThemeColorName {
	switch s {
	case stateOK:
		return theme.ColorNameSuccess
	case stateWarn:
		return theme.ColorNameWarning
	case stateFail:
		return theme.ColorNameError
	}
	return theme.ColorNamePlaceHolder
}

// stateIcon is a row's icon in its state's colour.
func stateIcon(s rowState) fyne.Resource {
	switch s {
	case stateOK:
		return theme.NewSuccessThemedResource(theme.ConfirmIcon())
	case stateLater:
		return theme.NewPrimaryThemedResource(theme.InfoIcon())
	case stateWarn:
		return theme.NewWarningThemedResource(theme.WarningIcon())
	}
	return theme.NewErrorThemedResource(theme.ErrorIcon())
}
