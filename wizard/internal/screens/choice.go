package screens

import (
	"image/color"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/canvas"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/driver/desktop"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
)

// choiceIconSize is a card's glyph: large enough to tell the cards apart
// at a glance.
const choiceIconSize = 32

// choiceCard is one choice as a card (Welcome's two paths, a platform):
// a radio or check mark, its glyph, its title and sub-line, and a status
// under them. Ticked, it takes the primary ring; disabled, it is quiet
// and takes no taps. Fyne's radios and checks have no card form and lay
// a long label beside their mark, so the card draws its own.
type choiceCard struct {
	widget.BaseWidget
	icon       fyne.Resource
	title, sub string
	// multi is a check mark (any number ticked) rather than a radio.
	multi    bool
	on       bool
	disabled bool
	status   *fyne.Container // what the card says of itself; empty for none
	tapped   func()
	hovered  bool
	focused  bool
}

func newChoiceCard(icon fyne.Resource, title, sub string, multi bool, tapped func()) *choiceCard {
	c := &choiceCard{icon: icon, title: title, sub: sub, multi: multi, tapped: tapped,
		status: container.NewHBox()}
	c.ExtendBaseWidget(c)
	return c
}

// setOn ticks the card or not; it does not run tapped.
func (c *choiceCard) setOn(on bool) {
	if c.on != on {
		c.on = on
		c.Refresh()
	}
}

// setStatus is the card's status line: a badge, a note, or nothing.
func (c *choiceCard) setStatus(objs ...fyne.CanvasObject) {
	c.status.Objects = objs
	c.status.Refresh()
	c.Refresh()
}

func (c *choiceCard) Enable()  { c.disabled = false; c.Refresh() }
func (c *choiceCard) Disable() { c.disabled = true; c.Refresh() }
func (c *choiceCard) Disabled() bool {
	return c.disabled
}

func (c *choiceCard) CreateRenderer() fyne.WidgetRenderer {
	mark := widget.NewIcon(nil)
	var img fyne.CanvasObject = layout.NewSpacer()
	var image *canvas.Image
	if c.icon != nil {
		image = canvas.NewImageFromResource(c.icon)
		image.FillMode = canvas.ImageFillContain
		image.SetMinSize(fyne.NewSquareSize(choiceIconSize))
		img = image
	}
	// Rich text, not Labels: a Label holds a tappable selection that would
	// take the card's taps.
	title := widget.NewRichText(&widget.TextSegment{Text: c.title, Style: widget.RichTextStyle{
		SizeName: sizeCardTitle, TextStyle: fyne.TextStyle{Bold: true}, ColorName: theme.ColorNameForeground}})
	title.Wrapping = fyne.TextWrapWord
	words := []fyne.CanvasObject{title}
	if c.sub != "" {
		words = append(words, smallText(c.sub, ""))
	}
	head := container.NewHBox(container.NewCenter(mark), img)
	// The status spans the card under the words: a badge beside the glyph
	// column would set three cards in a row wider than the page.
	body := container.NewVBox(container.NewBorder(nil, nil, container.NewVBox(head), nil,
		container.New(layout.NewCustomPaddedVBoxLayout(0), words...)), c.status)
	bg := newPanel(body, colorChoice, colorRing)
	r := &choiceRenderer{c: c, bg: bg, mark: mark, img: image, title: title}
	r.Refresh()
	return r
}

func (c *choiceCard) Tapped(*fyne.PointEvent) {
	if !c.disabled && c.tapped != nil {
		c.tapped()
	}
}

func (c *choiceCard) MouseIn(*desktop.MouseEvent)    { c.hovered = true; c.Refresh() }
func (c *choiceCard) MouseMoved(*desktop.MouseEvent) {}
func (c *choiceCard) MouseOut()                      { c.hovered = false; c.Refresh() }

func (c *choiceCard) Cursor() desktop.Cursor {
	if c.disabled {
		return desktop.DefaultCursor
	}
	return desktop.PointerCursor
}

// The keyboard reaches the cards as it does the buttons: Tab to one,
// Space or Return to choose it.
func (c *choiceCard) FocusGained()     { c.focused = true; c.Refresh() }
func (c *choiceCard) FocusLost()       { c.focused = false; c.Refresh() }
func (c *choiceCard) TypedRune(r rune) {}
func (c *choiceCard) TypedKey(e *fyne.KeyEvent) {
	switch e.Name {
	case fyne.KeySpace, fyne.KeyReturn, fyne.KeyEnter:
		c.Tapped(nil)
	}
}

type choiceRenderer struct {
	c     *choiceCard
	bg    *panel
	mark  *widget.Icon
	img   *canvas.Image
	title *widget.RichText
}

func (r *choiceRenderer) Layout(s fyne.Size)           { r.bg.Resize(s) }
func (r *choiceRenderer) MinSize() fyne.Size           { return r.bg.MinSize() }
func (r *choiceRenderer) Objects() []fyne.CanvasObject { return []fyne.CanvasObject{r.bg} }
func (r *choiceRenderer) Destroy()                     {}

// Refresh draws the state: the primary ring, two wide, on a ticked card;
// the hairline on the others; the focus and hover tints over the fill,
// as Fyne's buttons do; a disabled card in the disabled colours.
func (r *choiceRenderer) Refresh() {
	c := r.c
	ring, width := colorRing, float32(1)
	if c.on {
		ring, width = theme.ColorNamePrimary, 2
	}
	r.bg.fill, r.bg.ring, r.bg.ringWidth = colorChoice, ring, width
	r.mark.SetResource(c.markIcon())
	if seg, ok := r.title.Segments[0].(*widget.TextSegment); ok {
		seg.Style.ColorName = theme.ColorNameForeground
		if c.disabled {
			seg.Style.ColorName = theme.ColorNamePlaceHolder
		}
	}
	if r.img != nil {
		r.img.Translucency = 0
		if c.disabled {
			r.img.Translucency = 0.5
		}
		r.img.Refresh()
	}
	r.bg.tint = ""
	switch {
	case c.disabled:
	case c.focused:
		r.bg.tint = theme.ColorNameFocus
	case c.hovered:
		r.bg.tint = theme.ColorNameHover
	}
	r.title.Refresh()
	r.bg.Refresh()
}

// markIcon is the radio or check mark for the card's state: the primary
// when ticked, the input border otherwise, disabled when the card is.
func (c *choiceCard) markIcon() fyne.Resource {
	var res fyne.Resource
	switch {
	case c.multi && c.on:
		res = theme.CheckButtonCheckedIcon()
	case c.multi:
		res = theme.CheckButtonIcon()
	case c.on:
		res = theme.RadioButtonCheckedIcon()
	default:
		res = theme.RadioButtonIcon()
	}
	switch {
	case c.disabled:
		return theme.NewDisabledResource(res)
	case c.on:
		return theme.NewPrimaryThemedResource(res)
	}
	return theme.NewColoredResource(res, theme.ColorNamePlaceHolder)
}

// blend lays a translucent theme tint over a fill, as the hover and
// focus colours are meant to be drawn.
func blend(under, over color.Color) color.Color {
	// RGBA is alpha-premultiplied: over + under*(1-over's alpha).
	ur, ug, ub, ua := under.RGBA()
	or, og, ob, oa := over.RGBA()
	mix := func(u, o uint32) uint8 { return uint8((o + u*(0xffff-oa)/0xffff) >> 8) }
	return color.RGBA{R: mix(ur, or), G: mix(ug, og), B: mix(ub, ob), A: mix(ua, oa)}
}
