package screens

import (
	"image/color"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/canvas"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
)

// panel is a themed rounded box under its content (D3): the card, the
// chip, the badge, the drop zone, the setup step and the tinted rows are
// all panels. Its colours are theme names, read again on every Refresh,
// so a light or dark switch redraws it right. Fyne strokes solid lines
// only: where a board draws a dashed or inset ring, this draws a solid
// one.
type panel struct {
	widget.BaseWidget
	content fyne.CanvasObject
	fill    fyne.ThemeColorName // "" is no fill
	ring    fyne.ThemeColorName // "" is no ring
	// tint is laid over the fill: the hover and focus colours.
	tint fyne.ThemeColorName
	// ringWidth, radius and pad (the inner padding, each side) in points;
	// a negative radius is half the height, a pill.
	ringWidth, radius float32
	padX, padY        float32
}

func newPanel(content fyne.CanvasObject, fill, ring fyne.ThemeColorName) *panel {
	p := basePanel(content, fill, ring)
	p.ExtendBaseWidget(p)
	return p
}

// basePanel is a panel not yet extended, for a widget that embeds one:
// ExtendBaseWidget only takes the first widget it is given, and the
// renderer Fyne draws and refreshes is the outer widget's.
func basePanel(content fyne.CanvasObject, fill, ring fyne.ThemeColorName) *panel {
	return &panel{content: content, fill: fill, ring: ring, ringWidth: 1, radius: 8, padX: 14, padY: 12}
}

// setColors changes the fill and the ring, as a choice card does when it
// is ticked.
func (p *panel) setColors(fill, ring fyne.ThemeColorName, width float32) {
	p.fill, p.ring, p.ringWidth = fill, ring, width
	p.Refresh()
}

func (p *panel) CreateRenderer() fyne.WidgetRenderer {
	r := &panelRenderer{p: p, bg: canvas.NewRectangle(color.Transparent)}
	r.Refresh()
	return r
}

type panelRenderer struct {
	p  *panel
	bg *canvas.Rectangle
}

func (r *panelRenderer) Layout(s fyne.Size) {
	p := r.p
	r.p.content.Move(fyne.NewPos(p.padX, p.padY))
	r.p.content.Resize(fyne.NewSize(max(0, s.Width-2*p.padX), max(0, s.Height-2*p.padY)))
	r.shape(s)
}

func (r *panelRenderer) shape(s fyne.Size) {
	r.bg.Resize(s)
	if r.p.radius < 0 {
		r.bg.CornerRadius = s.Height / 2
	} else {
		r.bg.CornerRadius = r.p.radius
	}
}

func (r *panelRenderer) MinSize() fyne.Size {
	m := r.p.content.MinSize()
	return fyne.NewSize(m.Width+2*r.p.padX, m.Height+2*r.p.padY)
}

func (r *panelRenderer) Refresh() {
	r.bg.FillColor, r.bg.StrokeColor = color.Transparent, color.Transparent
	r.bg.StrokeWidth = 0
	if r.p.fill != "" {
		r.bg.FillColor = themeColor(r.p, r.p.fill)
	}
	if r.p.tint != "" {
		r.bg.FillColor = blend(r.bg.FillColor, themeColor(r.p, r.p.tint))
	}
	if r.p.ring != "" {
		r.bg.StrokeColor, r.bg.StrokeWidth = themeColor(r.p, r.p.ring), r.p.ringWidth
	}
	r.shape(r.p.Size())
	r.bg.Refresh()
	r.p.content.Refresh()
}

func (r *panelRenderer) Objects() []fyne.CanvasObject { return []fyne.CanvasObject{r.bg, r.p.content} }
func (r *panelRenderer) Destroy()                     {}

// themeColor is a colour by name from the widget's own theme: a widget
// inside a theme override gets the override's.
func themeColor(w fyne.Widget, n fyne.ThemeColorName) color.Color {
	th := theme.Current()
	if t, ok := w.(interface{ Theme() fyne.Theme }); ok {
		th = t.Theme()
	}
	return th.Color(n, fyne.CurrentApp().Settings().ThemeVariant())
}

// card is a group of a page's rows on the card's fill, in its ring.
func card(objs ...fyne.CanvasObject) *panel {
	return newPanel(container.NewVBox(objs...), colorCard, colorRing)
}

// smallText is a sub-line or a status: the small size, in the quiet
// colour unless c names another.
func smallText(text string, c fyne.ThemeColorName) *quietText {
	q := newQuiet(sizeSmall, fyne.TextAlignLeading, fyne.TextStyle{})
	q.Wrapping = fyne.TextWrapWord
	q.SetText(text)
	if c != "" {
		q.SetColor(c)
	}
	return q
}

// heading is a page's or a card's heading in the given size.
func heading(text string, size fyne.ThemeSizeName) *widget.RichText {
	t := widget.NewRichText(&widget.TextSegment{Text: text, Style: widget.RichTextStyle{
		SizeName: size, TextStyle: fyne.TextStyle{Bold: true}, ColorName: theme.ColorNameForeground}})
	t.Wrapping = fyne.TextWrapWord
	return t
}

// pill is a kind of state a chip or badge shows: its fill and its ink.
type pill int

const (
	pillQuiet pill = iota
	pillBusy
	pillOK
	pillWarn
	pillBad
	pillAccent
	// pillNeutral is the boards' grey pill with the text's own ink: a
	// fact (the device's tweak, a step's number), not a state.
	pillNeutral
)

func (k pill) colors() (fill, ink fyne.ThemeColorName) {
	switch k {
	case pillOK:
		return colorOKFill, colorOKInk
	case pillWarn:
		return colorWarnFill, colorWarnInk
	case pillBad:
		return colorBadFill, colorBadInk
	case pillAccent:
		return theme.ColorNamePrimary, theme.ColorNameForegroundOnPrimary
	case pillBusy:
		return colorRunTint, theme.ColorNameForeground
	case pillNeutral:
		return theme.ColorNameButton, theme.ColorNameForeground
	}
	return theme.ColorNameButton, theme.ColorNamePlaceHolder
}

// chip is the header's status: where getting ready is, in a pill, with
// a spinner while it runs and an icon after. The words carry the state;
// the colour and the icon repeat it.
type chip struct {
	*panel
	text    *quietText
	icon    *widget.Icon
	spin    *widget.Activity
	spinBox *fyne.Container
	kind    pill
}

func newChip() *chip {
	c := &chip{text: newQuiet(sizeSmall, fyne.TextAlignLeading, fyne.TextStyle{Bold: true}),
		icon: widget.NewIcon(nil), spin: widget.NewActivity()}
	c.spinBox = container.NewGridWrap(fyne.NewSquareSize(14), c.spin)
	iconBox := container.NewGridWrap(fyne.NewSquareSize(14), c.icon)
	row := container.New(layout.NewCustomPaddedHBoxLayout(6),
		container.NewCenter(container.NewStack(c.spinBox, iconBox)), c.text)
	c.panel = basePanel(row, "", "")
	c.ExtendBaseWidget(c)
	c.radius, c.padX, c.padY = -1, 10, 2
	c.set(pillQuiet, "")
	return c
}

// set shows a state; "" hides the chip.
func (c *chip) set(k pill, text string) {
	c.kind = k
	fill, ink := k.colors()
	c.text.SetText(text)
	c.text.SetColor(ink)
	c.setColors(fill, "", 0)
	switch k {
	case pillBusy:
		c.icon.SetResource(nil)
		c.spinBox.Show()
		c.spin.Start()
	default:
		c.spin.Stop()
		c.spinBox.Hide()
		c.icon.SetResource(pillIcon(k))
	}
	if text == "" {
		c.Hide()
	} else {
		c.Show()
	}
}

// Text is what the chip says, for the tests.
func (c *chip) Text() string { return c.text.Text() }

func pillIcon(k pill) fyne.Resource {
	switch k {
	case pillOK:
		return theme.NewColoredResource(theme.ConfirmIcon(), colorOKInk)
	case pillWarn:
		return theme.NewColoredResource(theme.WarningIcon(), colorWarnInk)
	case pillBad:
		return theme.NewColoredResource(theme.ErrorIcon(), colorBadInk)
	}
	return nil
}

// badge is a short state in a pill (Ready, Not on this computer).
func badge(k pill, text string) *panel {
	fill, ink := k.colors()
	t := newQuiet(sizeSmall, fyne.TextAlignLeading, fyne.TextStyle{Bold: true})
	t.SetText(text)
	t.SetColor(ink)
	p := newPanel(t, fill, "")
	p.radius, p.padX, p.padY = -1, 8, 0
	return p
}

// iconTile is a glyph on the tile's blue: the header's game icon.
func iconTile(res fyne.Resource, size float32) fyne.CanvasObject {
	img := canvas.NewImageFromResource(res)
	img.FillMode = canvas.ImageFillContain
	img.SetMinSize(fyne.NewSquareSize(size - 8))
	p := newPanel(container.NewCenter(img), colorTile, "")
	p.radius, p.padX, p.padY = 7, 4, 4
	return container.NewGridWrap(fyne.NewSquareSize(size), p)
}

// rule is the hairline between the header, the page and the footer.
func rule() fyne.CanvasObject {
	r := newPanel(layout.NewSpacer(), colorRule, "")
	r.radius, r.padX, r.padY = 0, 0, 0
	return container.New(&fixedHeight{h: 1}, r)
}

// fixedHeight lays its objects out at a fixed height, the width given.
type fixedHeight struct{ h float32 }

func (f *fixedHeight) Layout(objs []fyne.CanvasObject, s fyne.Size) {
	for _, o := range objs {
		o.Move(fyne.NewPos(0, 0))
		o.Resize(fyne.NewSize(s.Width, f.h))
	}
}

func (f *fixedHeight) MinSize([]fyne.CanvasObject) fyne.Size { return fyne.NewSize(0, f.h) }

// fixedWidth lays its objects out at a fixed width, centred in the
// height given: Review's term column.
type fixedWidth struct{ w float32 }

func (f *fixedWidth) Layout(objs []fyne.CanvasObject, s fyne.Size) {
	for _, o := range objs {
		h := o.MinSize().Height
		o.Move(fyne.NewPos(0, (s.Height-h)/2))
		o.Resize(fyne.NewSize(f.w, h))
	}
}

func (f *fixedWidth) MinSize(objs []fyne.CanvasObject) fyne.Size {
	var h float32
	for _, o := range objs {
		h = max(h, o.MinSize().Height)
	}
	return fyne.NewSize(f.w, h)
}

// minWidth lays its one object out at least w wide: Fyne has no window
// minimum, so the page column keeps the boards' 720 (D4) by asking for it.
type minWidth struct{ w float32 }

func (m *minWidth) Layout(objs []fyne.CanvasObject, s fyne.Size) {
	for _, o := range objs {
		o.Move(fyne.NewPos(0, 0))
		o.Resize(s)
	}
}

func (m *minWidth) MinSize(objs []fyne.CanvasObject) fyne.Size {
	var out fyne.Size
	for _, o := range objs {
		out = out.Max(o.MinSize())
	}
	out.Width = max(out.Width, m.w)
	return out
}

// primaryButton is the footer's moving-on button, Next under whatever
// label its page gives it (Start, Build, Quit): the darker blue the user
// chose for Next and Start only (D6), every other control keeping the
// primary.
// The button itself is returned for its handlers; obj is what goes in
// the layout.
func primaryButton(label string, icon fyne.Resource, tapped func()) (b *widget.Button, obj fyne.CanvasObject) {
	b = widget.NewButtonWithIcon(label, icon, tapped)
	b.Importance = widget.HighImportance
	return b, container.NewThemeOverride(b, moveOnTheme{})
}

// highButton is a page's own call to act (Try again, Install now): the
// primary blue, not the footer's (D6).
func highButton(label string, icon fyne.Resource, tapped func()) *widget.Button {
	b := widget.NewButtonWithIcon(label, icon, tapped)
	b.Importance = widget.HighImportance
	return b
}
