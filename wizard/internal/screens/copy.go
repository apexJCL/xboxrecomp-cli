package screens

import (
	"fmt"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"

	"wizard/internal/hostinfo"
)

// Every sentence a player reads, in one place. The player has no build
// knowledge: no tool names, no commands, no CLI words here (TestCopy
// checks); the CLI's own lines stay in the rows' details and the log
// pane, where someone helping the player can ask for them. The game is
// named only through the config.

// The frame.
const (
	stepText   = "Step %d of %d"
	footerText = "Build wizard %s"
	footerDev  = "Build wizard %s (developer build)"
	devRelease = "developer build of the working tree"
	// The local-source banner (D14), on every screen and in --dry.
	localBanner      = "Local source: %s, not a release; nothing is published"
	localBannerDirty = "uncommitted changes in %s are not built"
	techPins         = "Wizard %s; release %s (%s); xboxrecomp-cli %s; toolkit %s"
	nextText         = "Next"
	backText         = "Back"
	startText        = "Start"
	// The header (D4): the path under the game's name, the chip for where
	// getting ready is (D5), and Get help.
	headWelcome = "Build wizard"
	headFresh   = "Play · Fresh build"
	headUpdate  = "Play · Update build"
	chipBusy    = "Getting your computer ready…"
	chipReady   = "Your computer is ready"
	chipNeeds   = "One thing needs you"
	chipStopped = "Getting ready stopped"
	helpButton  = "Get help"
	// The stepper's names, one per step of the chosen path.
	stepYourGame  = "Your game"
	stepPlatforms = "Platforms"
	stepOptions   = "Options"
	stepReview    = "Review"
	stepDevice    = "Device"
	stepChanges   = "Changes"
)

// Welcome.
const (
	titleWelcome    = "Welcome"
	noGameLead      = "No game inside."
	downloadsLead   = "Downloads only what it needs."
	downloadsText   = "The free build tools and the game's source code come from their official sites, and each download is checked against a known checksum."
	sendsLead       = "Sends nothing of yours."
	foldersTitle    = "Folders and updates"
	buildFolder     = "Build folder"
	buildFolderIs   = "The tools, the source code and the build go here. About %d GB."
	outputFolder    = "Output folder"
	outputFolderIs  = "The finished game bundle goes here. About %d GB."
	changeText      = "Change…"
	updateCheckText = "Check for a newer wizard"
	unsignedText    = "This program is not signed; the release page lists each download's SHA256."
	newerKeepsText  = "This one keeps working. Download the new one from the release page if you like."
	openReleaseText = "Open the release page"
	closeText       = "Close"
	pickFolderTitle = "Build folder"
	pickOutTitle    = "Output folder"
)

// The open-source credits: the footer's button and its dialog.
const (
	creditsButton  = "♥️ Open-source"
	creditsTitle   = "Open-source credits"
	creditsNotices = "NOTICES.txt, which came with the wizard, holds each licence's full text."
	// What the project does for the build, then its licence.
	creditMeta = "%s · %s"
)

func welcomeHeading(game string) string { return fmt.Sprintf("Build %s for your own computer", game) }

// welcomeIntro names the computers the config's targets build for; the
// build time is the game's, so it is not promised here.
func welcomeIntro(game string, targets []string) string {
	// The Steam Deck item goes last and the list takes a serial comma, so
	// "such as the Steam Deck" cannot read as joined to the next item.
	ordered := slices.Clone(targets)
	slices.SortStableFunc(ordered, func(a, b string) int { return targetRank(a) - targetRank(b) })
	var on []string
	for _, t := range ordered {
		if c, ok := targetComputer[t]; ok {
			on = append(on, c)
		} else {
			on = append(on, t)
		}
	}
	list := strings.Join(on, ", ")
	switch n := len(on); {
	case n == 2:
		list = on[0] + " or " + on[1]
	case n > 2:
		list = strings.Join(on[:n-1], ", ") + ", or " + on[n-1]
	}
	return fmt.Sprintf("This wizard turns your own copy of %s into a version that runs on %s. "+
		"It asks a few questions, then the build runs on its own; this can take a while.", game, list)
}

func targetRank(t string) int {
	if t == "steamos" {
		return 1
	}
	return 0
}

// lowerFirst lowers a sentence's first letter, for use after a colon.
func lowerFirst(s string) string {
	r, n := utf8.DecodeRuneInString(s)
	if n == 0 {
		return s
	}
	return string(unicode.ToLower(r)) + s[n:]
}

// targetComputer is a target as the computer it runs on, for a sentence.
var targetComputer = map[string]string{
	"windows": "a Windows PC",
	"macos":   "a Mac",
	"steamos": "a Linux PC such as the Steam Deck",
	"android": "an Android phone or tablet",
}

func noGameText(game string) string {
	return fmt.Sprintf("This program holds no code or files from %s. The game comes from your own disc image or game folder, "+
		"and what it builds is for your own computers only.", game)
}

// sendsText is true of the code: update.Latest is one GET with no body
// and no identifying header; every other request is a download by
// checksum or the clone.
// The first check waits until the player leaves the Welcome page, so the
// box below is seen before anything goes out.
const sendsText = "Your game, your files and your settings stay on this computer. " +
	"Apart from the downloads above, the only other request is a check for a newer wizard, which you can turn off below."

// What went wrong, wherever it went wrong: the player reads a plain
// sentence and where the log is; the error's own words go to the log
// and to the Copy error button, for whoever helps them.
const (
	errorTitle      = "Something went wrong"
	errorText       = "The wizard could not finish that step."
	installNoScript = "The build has no install.sh, so the wizard cannot install it. Build it again, or install it by hand."
	errorSeeLog     = "The log says what went wrong. Send it, or the error, to whoever helps you:"
	copyErrorText   = "Copy error"
	copyLogPathText = "Copy log path"
)

// The help report (helpreport.go): what it is, its two steps, and the
// Done page's card that opens it. The report's own lines are for whoever
// helps, in the CLI's words (the tech consts below).
const (
	helpTitle        = "Get help with this build"
	helpTitlePlain   = "Get help"
	helpIntro        = "Whoever helps you needs the technical side. This report has all of it, so you don't have to know what it means."
	helpCopyStep     = "Copy the report"
	helpPrivacy      = "No game files. Your home folder is shortened to ~ and your user and computer names are replaced. Read it before you post: nothing is sent until you do."
	copyReportText   = "Copy report"
	saveReportText   = "Save as a file…"
	saveReportTitle  = "Save the help report"
	helpCopied       = "Copied. Paste it wherever you ask for help."
	helpSaved        = "Saved to %s."
	helpNotSaved     = "The report could not be saved there. Pick another folder."
	helpPostStep     = "Post it where it helps"
	helpGameCard     = "Compiling or playing the game"
	helpBuildCard    = "Downloads, translating or this wizard"
	helpOnGitHub     = "%s, on GitHub"
	helpSuggested    = " · suggested"
	helpPostNote     = "Opens the browser with the report filled in. Share the report or the log, never the finished game or your game files."
	helpPostNoteCopy = "Opens the browser; paste the report there. Share the report or the log, never the finished game or your game files."
	helpTooLong      = "This report is too long to fill in for you: choosing a page below copies it, and you paste it into the page that opens."
	helpPasteNow     = "The report is copied: paste it into the page that opened."
	helpNowhere      = "This game has no public page for reports: copy or save the report and send it to whoever helps you."
	// The issue's body when the report is on the clipboard instead.
	issuePaste = "The report is on the clipboard: paste it here."
	// The Failed page's card (the board's): it opens the report.
	helpCardTitle  = "Stuck? Send a help report"
	helpCardSub    = "One report holds what went wrong and where. Never your game files."
	helpCardButton = "Make a help report"
)

// The report's lines and the issue's title: for whoever helps, so the
// CLI's words are kept.
const (
	techReportHead  = "### %s build wizard report"
	techComputer    = "Computer: %s"
	techMemory      = "%s memory (%s free)"
	techMemoryTotal = "%s memory"
	techCores       = "%d cores"
	techPath        = "Path: %s · platforms: %s · options: %s"
	techFresh       = "Fresh build"
	techUpdate      = "Update build"
	techNoPath      = "not chosen yet"
	techNone        = "none"
	techDefaults    = "defaults"
	techClean       = "clean"
	techJobs        = "jobs=%d"
	techDownloads   = "Downloads checked: %d"
	techStopped     = "Stopped at: %s"
	techExit        = "exit status %d"
	techAfter       = "%s in"
	techCommand     = "Command: %s"
	techLog         = "Log: %s"
	techCanceled    = "Stopped at: the player stopped the build"
	techReady       = "Stopped at: getting ready · %v"
	techError       = "Error: %v"
	techBuilding    = "Building: %s in"
	techPage        = "Page: %s"
	techLast        = "Last lines:"
	techTitleBuild  = "%s: the build stopped at %s"
	techTitleReady  = "%s: getting ready stopped"
	techTitleError  = "%s: wizard error"
	techTitleHelp   = "%s: build wizard help"
)

func newerTitle(tag string) string { return "A newer wizard is available: " + tag }

// Checks.
const (
	titleChecks     = "Checks"
	retryText       = "Retry"
	detailsText     = "Details"
	hideDetailsText = "Hide details"
	copyText        = "Copy"
	checksDone      = "Checks finished."
	checksStopped   = "The checks stopped: %s"
	prepareOther    = "Something went wrong while getting ready."

	rowTools      = "Build tools"
	rowSource     = "Game source"
	rowNotes      = "Notes"
	rowComputer   = "This computer"
	statusEnough  = "Enough memory and disk space"
	statusUnknown = "unknown"
	rowPrepare    = "Getting ready"

	statusChecking  = "Checking…"
	statusReady     = "Ready"
	statusFetched   = "Fetched when the build starts"
	statusNotPinned = "Not at the release's version"
	statusDevMode   = "Not at the release's version (developer mode)"
	statusLocal     = "A local source, not a release"
	statusBuildable = "Can be built on this computer"
	statusNeeds     = "Needs something first"
	statusNotes     = "Worth knowing"
	statusFailed    = "Could not finish"
	statusLowRes    = "Short of memory or disk space"

	computerSays    = "Memory: %s (%s free now). Cores: %s. Disk: %s free. The build will compile %d files at a time."
	computerOne     = "Memory: %s (%s free now). Cores: %s. Disk: %s free. The build will compile one file at a time."
	computerLowMem  = "Little memory is free, so the build compiles one file at a time and takes longer. Closing other programs (a browser, a game) lets it go faster."
	computerTool    = "One step of the build needs a lot of memory on its own. Close other programs before you start, or the computer may slow down a lot."
	computerLowDisk = "The build folder's disk has %s free and the build needs about %s. Free some space before you start: the build stops if there is not enough."

	toolsFetched = "The build fetches these itself: %s."
	toolsAllHere = "Every build tool is in place."
	sourceAt     = "%s %s in %s"
	sourceDev    = "%s, as it is (developer mode)"
	sourceLocal  = "%s at %s, cloned into %s (local source)"

	installCLT      = "Install Apple's Command Line Tools"
	installHomebrew = "Install Homebrew"
	installBrew     = "Install: %s"
	runInTerminal   = "Run in a terminal: %s"
	cltOpened       = "Apple's installer is open; this page checks again when it finishes."
	homebrewOpened  = "Homebrew's installer is open in Terminal; this page checks again when it finishes."

	blockCLT        = "Apple's Command Line Tools are not installed. They bring git and the compiler. The button opens Apple's installer; it takes a few minutes, and this page checks again when it is done."
	blockBrewHave   = "Some libraries from Homebrew are missing: %s. The button installs them; no password is needed."
	blockBrewNone   = "The build needs a few libraries from Homebrew, which is not installed. The button opens Homebrew's installer in Terminal, where it asks for your password."
	blockNSIS       = "Making a Windows setup program needs NSIS (makensis)."
	blockNSISBrew   = "The button installs it."
	blockNSISNoBrew = "It comes from Homebrew, which is not installed yet: the button opens Homebrew's installer in Terminal, where it asks for your password. Then this page offers NSIS."
	blockNSISSudo   = "Run this in a terminal (it asks for your password there): %s"
	blockNSISOther  = "On this system it runs in a container: %s"
	blockMacOnly    = "A Mac app can only be built on a Mac. Pick another platform, or run this wizard on a Mac."
	prepareOverlap  = "The build folder %s and the game's saves folder %s overlap. Pick another build folder on the Welcome page, so your saves stay apart from the build."
	prepareNoSpace  = "The build folder's disk has %.1f GB free and this needs about %.1f GB. Free some space, or pick another build folder on the Welcome page."
	gitMissingMac   = "git comes with Apple's Command Line Tools, which this Mac does not have yet."
	gitMissingOther = "This system has no git, which the build needs. Install it with: %s"
)

// platformName is a platform's short name, for the lines that list
// several: the build's headings, the Summary's and the Done page's.
var platformName = map[string]string{
	"windows": "Windows",
	"macos":   "macOS",
	"steamos": "Steam Deck or Linux",
	"android": "Android",
}

// targetRowName names a platform row of the checks table.
var targetRowName = map[string]string{
	"windows": "Build for Windows",
	"macos":   "Build for macOS",
	"steamos": "Build for Steam Deck or Linux",
	"android": "Build for Android",
}

// Your game.
const (
	titleDump       = "Your game"
	chooseImage     = "Choose a disc image…"
	chooseFolder    = "Choose a folder…"
	dumpPlaceholder = "or type the path here"
	dumpNothing     = "Nothing was found at %s."
	dumpNoXBE       = "%s has no default.xbe. Pick the game's top folder, or the disc image."
	disksTitle      = "Disc images"
	dumpNoSpaceOut  = "The output folder's disk has %.1f GB free and the bundle needs about %.1f GB. Free some space, or pick another output folder on the Welcome page."
)

// outClashText says why an output folder is refused, by hostinfo.OutClash.
var outClashText = map[string]string{
	hostinfo.ClashData: "The output folder must not be, hold or sit inside the game's data folder, where your saves and settings live. Pick another one.",
	hostinfo.ClashSrc:  "The output folder must not be, hold or sit inside the build folder's src folder, which a rebuild rewrites. Pick another one.",
	hostinfo.ClashDump: "The output folder must not be, hold or sit inside your game's folder. Pick another output folder on the Welcome page.",
}

func dumpIntro(game string) string {
	return fmt.Sprintf("Pick your own copy of %s: a disc image (.iso or .xiso), or the folder that holds default.xbe. "+
		"The wizard checks that it is the right game and copies the files into its own folder; your original is not changed.", game)
}

func dumpDialogTitle(game string) string { return "Your copy of " + game }

// Your game checks itself (D6): the drop zone and the checked card.
const (
	dropTitle      = "Drop your disc image or game folder here"
	dropSub        = "Or choose it below. An image ends in .iso or .xiso; a folder holds default.xbe."
	dumpTyped      = "Or type its path:"
	dumpArchive    = "%s is a compressed archive. Unpack it first, then choose the disc image or the folder inside."
	titleChecked   = "Your game checked"
	dumpKindImage  = "A disc image"
	dumpKindFolder = "A game folder with default.xbe"
	dumpSpaceOK    = "Enough free space for the build and the finished game"
	dumpWaiting    = "Waiting for %s to finish downloading; then the wizard checks the game itself."
	dumpAsking     = "Checking that this is the right game…"
	dumpNoTools    = "Getting ready stopped, so the game itself is checked when the build starts."
	dumpFine       = "This is %s"
	dumpRelease    = "%s, %s"
	dumpOwnCode    = "The game's own code, unchanged"
	dumpNoVerdict  = "The game could not be checked here; the build checks it again before it starts."
	// What getting ready is on, for the waiting line.
	readyTools    = "the build tools"
	readySource   = "the game's source code"
	readyComputer = "checking this computer"
)

// Platform.
const (
	titleTarget = "Platforms"
	targetIntro = "Which computers is the game for? This one is already ticked. Tick more to make an installer for each in one run: the shared work is done once. A build for another computer of yours is copied there and installed the same way."
	// An update patches one platform's build.
	// A platform card's sub-line and status (D7).
	targetHere      = "This computer"
	targetCopy      = "Copy it over after the build"
	targetMacOnly   = "A Mac app is built on a Mac"
	targetReady     = "Ready"
	targetNeedsStep = "Needs the step above"
	targetNotHere   = "Not on this computer"
	oneThingFirst   = "One thing first: %s"
	whatChecked     = "What was checked"
	verifiedText    = "%d downloads checked against their known checksums."
	targetDeck      = "On a Steam Deck the build is slow and needs a lot of memory; a PC or Mac is faster."
)

// Options.
const (
	titleOptions    = "Options"
	optionsIntro    = "The game starts with these. Most players leave them as they are."
	optionsReset    = "Reset to recommended"
	optionsNone     = "This game has no settings to choose here."
	optionsLater    = "Later, change these and more in config.toml: %s"
	optionsNoConfig = "This version of the game has no settings file to change later."
	optionLabelled  = "%s (%s)"
	optionFontFound = "%s is installed."
)

// The texture choice (D11): its estimate line, the Configure button and
// the lines around it.
const (
	texAsking      = "Estimate: counting the textures…"
	texNoEstimate  = "Estimate: the checks have not run yet."
	texNotMeasured = "Estimate: not measured yet. The build counts the textures first."
	texArchives    = "From the archives only: textures the game makes while it runs are not counted yet."
	texValue       = "%s: about %s, %s"
	texValueNoTime = "%s: time not measured yet, %s"
	texUnmeasured  = "Not timed on this computer yet: %s."
	texMinutes     = "%d min"
	texUnderMinute = "under a minute"
	texConfigure   = "Configure…"
	texNeedChecks  = "Configure opens once the checks have passed."
	texNeedDump    = "Configure needs your game files: choose them on the Your game page."
	texStarting    = "Starting the texture page…"
	texOpened      = "The texture page is open in your browser. It stops when you leave this page."
	texFailed      = "The texture page did not start. The wizard's log says why."
	texSaved       = "Saved: %s"
	texNote        = "Upscalers that use a neural network (CNN) need a tool you install yourself; the built-in filters need nothing."
	texReplaced    = "The texture preset replaces the HUD pack: a build carries one pack, so this one is not made while a preset is chosen."
	texSummary     = "Textures: %s, with %s (sha256 %s)"
	texSummaryStd  = "Textures: %s, with the game's defaults"
)

// Summary.
const (
	titleSummary     = "Review"
	reviewGame       = "Game"
	reviewGameText   = "%s %s"
	reviewFor        = "For"
	reviewSettings   = "Settings"
	reviewFinished   = "Finished game"
	reviewShipped    = "As shipped"
	reviewAdvanced   = "Advanced"
	reviewChange     = "Change"
	summaryNext      = "Build"
	summaryDataFor   = "%s: saves and settings go in %s."
	summarySetting   = "%s: %s"
	summaryData      = "Saves and settings go in %s on the computer you install it on."
	technicalDetails = "Technical details"
	techSteps        = "The build runs, in the game's folder:"
	techSeed         = "config.toml for a first install:"
	techNoSeed       = "Every option at its default: no config.toml is written."
	techPlan         = "The plan, from package --plan --json:"
	summaryDiskAll   = "There is not enough free disk space for all these platforms in one run: they need %s in %s and %s is free. Untick a platform or free some space: the platforms after the space runs out stop otherwise."
	summaryDisk      = "There is not enough free disk space for this build (%s). Free some space before you build: the build stops at the start otherwise."
	summaryJobs      = "Build jobs"
	jobsAuto         = "Automatic"
	jobsAutoN        = "Automatic (%d at a time)"
	jobsHint         = "How many files the build compiles at once. Automatic fits them in the memory free when it starts; fewer is slower and leaves more for other programs."
)

// Building.
const (
	titleBuild       = "Building"
	buildIntro       = "This takes a while. You can keep using your computer; closing this window stops the build."
	buildPrepare     = "Getting ready"
	buildAll         = "%s in all"
	buildPart        = "Part %d of %d"
	buildPct         = "%d%%"
	buildSep         = " · "
	partLog          = "Log"
	partHideLog      = "Hide log"
	partWaiting      = "waiting"
	partNotRun       = "not run"
	partDone         = "done · %s"
	partFailed       = "failed · %s"
	partSkipped      = "not needed"
	partStopped      = "stopped · %s"
	cancelText       = "Cancel"
	stopTitle        = "Are you sure?"
	stopBack         = "Go back"
	stopConfirm      = "Cancel Build"
	quitTitle        = "A build is running"
	androidQuitTitle = "The phone is being set up"
	// The re-run skips import, setup and generate once they are done and
	// ninja keeps every compiled object, but nothing resumes inside a
	// step and the HUD pack and the staging are redone (the
	// wizard-test-notes design, D6): "most", not "from where it stopped".
	stopText        = "Next time, the build reuses most of what already finished."
	quitText        = "A build is running. Stop it and quit? Next time, the build reuses most of what already finished."
	androidQuitText = "The wizard is still installing the game on your phone. Stop it and quit? The next install copies the game files again from the start."
)

// partNames are the build's parts in the player's words, by the CLI's
// command or stage name; a name not here shows as the CLI prints it.
var partNames = map[string]string{
	"import":      "Copy your game files",
	"enhance hud": "Redraw the HUD and menus",
	"textures":    "Sharpen the textures",
	"plan":        "Build the game",
	"setup":       "Get the tools",
	"generate":    "Translate the game's code",
	"build":       "Compile",
	"package":     "Make the installer",
}

// Done.
const (
	titleDone        = "Done"
	titleStopped     = "The build stopped"
	doneNext         = "Quit"
	startOverText    = "Start over"
	backToReview     = "Back to review"
	tryAgainText     = "Try again"
	failedHeading    = "The build stopped at “%s”"
	doneReady        = "Your build is ready."
	openBundleFolder = "Open the folder"
	installNowText   = "Install now"
	doneData         = "Saves and settings live in %s on the computer you install it on."
	// One run, several computers: what each one got.
	doneReadyFor      = "The %s build is ready."
	doneSome          = "Some builds are ready; the others stopped. Each computer's end:"
	donePlatformMade  = "%s: ready"
	donePlatformStop  = "%s: stopped at %s"
	donePlatformNot   = "%s: not built. It shares the work that failed, so it would fail the same way."
	donePlatformAbort = "%s: not built. You stopped the build."
	doneSaid          = "What the build said:"
	doneCanceled      = "You stopped the build."
	openLogFolder     = "Open the log folder"
	doneRetry         = "Try again runs the build again and reuses most of what already finished."
	doneDisk          = "There was not enough free disk space for the build. The message above says how much it needs and where: free that much, then press Retry."
)

// The notice on the Done page (notice.go): the lead and the tail in bold,
// the body names the game.
const (
	noticeLead = "For your own computers only."
	noticeBody = "The bundle holds your own copy of %s and code made from it."
	noticeTail = "Never share, upload or publish it."
)

// installText is docs/packaging.md's install step for each target.
var installText = map[string]string{
	"windows": "Run the setup program on the Windows PC. It installs for your user only and adds a Start menu entry. " +
		"Installing copies the game files again, so the PC needs about as much free space as the bundle takes.",
	"macos":   "Open the .dmg and drag the app to Applications. The first time, right-click the app and choose Open (it is not signed).",
	"steamos": "Copy the .tar to the Steam Deck or Linux PC, unpack it and run ./install.sh --steam in a terminal: it installs the game and adds it to Steam.",
	"android": "Connect the phone or tablet to this computer with a USB cable, then install the app and copy the game files to it below.",
}

// The build folder's line on Welcome and the disk line on Done (D13). A
// player never reads "patch", "base" or a version's commits here: an
// update is for a version, which shows as its date and time.
const (
	folderFoundRelease = "Build folder found: %s %s (%s). This release will reuse it."
	folderFoundDev     = "Build folder found: %s, a developer build at %s. This release will reuse it."
	folderFoundLocal   = "Build folder found: %s at %s. The local source %s will reuse it."
	diskMeasuring      = "Build folder: measuring…"
	diskLine           = "Build folder: %s"
	diskFreeing        = "Build folder: freeing space…"
	diskFreed          = "Freed %s. Build folder: %s"
	diskFreeFailed     = "Build folder: the space could not be freed; the wizard's log says why."
	freeSpaceText      = "Free space"
	freeTitle          = "Free space?"
	freeText           = "This deletes the compiled program and the bundles kept in the build folder. " +
		"Your game files and the translated code stay, and the output folder is not touched. The next build compiles again."
)

// The two paths (the wizard-paths design, D1): the choice on Welcome,
// what the device has now (D2), the changes (D9), and what the Summary,
// the failure page and Done say of an update (D7, D8).
const (
	pathHeading    = "What do you want to make?"
	pathFresh      = "Fresh build"
	pathFreshHint  = "A complete installer: for a first install, a new device, or to start over. Your saves and settings on the device are kept."
	pathUpdate     = "Update build"
	pathUpdateHint = "A small update for a device that already has a build made with this wizard. Only what changed is copied."
	pathPickHint   = "Pick one to see what it makes."
	pathFreshSub   = "A complete installer"
	pathUpdateSub  = "A small update for a build you have"

	titleHas        = "Which build is on the device?"
	hasIntro        = "An update only works on the build it was made for."
	hasWaiting      = "Waiting for %s to finish downloading; then the wizard lists the builds made here."
	hasAsking       = "Looking for the builds made here…"
	hasNoPlan       = "The builds made here could not be listed. Pick a file from the device, or make a Fresh build."
	hasNone         = "No build for %s was made in this build folder yet. Pick a file from the device, or make a Fresh build."
	hasInstalled    = "This computer's install · %s"
	hasBuild        = "%s, made %s"
	hasFile         = "Not listed? Pick a file from the device…"
	hasFileChosen   = "From the device: %s"
	hasFileWhere    = "The file is manifest.json, at %s on %s. Copy it here and pick it."
	hasStatus       = "On the Steam Deck or Linux PC, run ./install.sh status in the game's folder: it shows the update ID."
	hasDetail       = "Update ID %s · %s"
	hasSize         = " · update about %s"
	hasNoTweaks     = "no tweaks"
	hasCannot       = "It cannot take this update (%s)."
	hasUnreadable   = "Its record cannot be read."
	hasSameCode     = "the code is the same: an update to it changes its tweaks"
	pickManifest    = "The device's manifest.json"
	freshInstead    = "Make a Fresh build instead"
	cannotLayout    = "The game data layout changed since that build, so it can't be updated."
	cannotShare     = "This update would be most of the full installer (%s)."
	cannotShareAny  = "This update would be most of the full installer."
	cannotGuard     = "That build has tweaks, and this update does not say whether to keep them. Tick the box to make them new, or clear them."
	cannotGameFiles = "That build was made from other game files, so it can't be updated."
	cannotDeletes   = "This update would remove game files that build has, so it is not made."
	cannotSame      = "Nothing changed since that build."
	cannotKeep      = "The device's tweaks cannot be made again the same here. Tick the box to make them new, or clear them."
	cannotOther     = "An update cannot be made for that build."
	titleChanges    = "What should the update change?"
	changesIntro    = "The new version's code always comes along. Tweaks are up to you."
	changesNow      = "On the device now:"
	changesShipped  = "Want the device back to how the game shipped?"
	changesUnclear  = "Keep previous tweaks"
	changesAsking   = "Checking what the update needs…"
	changesClear    = "Clear previous tweaks"
	changesDisc     = "The game files in the build folder are missing or changed: the next page asks for your game."
	changesNoDisc   = "Your game is not needed: the build folder has its files."
	changesConfig   = "The game's settings are in config.toml on the device (%s). An update never changes them."
	changesOverride = "Your config.toml (%s) sets %s = %q, which overrides this build's choice. Remove that line to use it."
	changesStatic   = "If your config.toml on the device sets pack under [textures], it overrides this. The installer will say so."
	summaryAsking   = "Checking what the build will make…"
	summaryRebuild  = "Rebuild everything"
	rebuildHint     = "Slower. Only for when a build misbehaves: your game files and the translated code stay."
	summaryUpdates  = "%s · %s, update ID %s"
	summaryUpdFile  = "%s · from the device: %s"
	reviewDevice    = "Device"
	reviewChanges   = "Changes"
	reviewYourGame  = "Your game"
	reviewUpdate    = "Finished update"
	summaryFresh    = "Makes: the full installer%s"
	summaryFreshFor = "Makes: the full installer for %s%s"
	summaryModData  = "Your game's data is modded (%s); its code is the one this port was made from."
	modCodeTitle    = "Modded game code"
	modCodeText     = "Your game's code differs from the one this port was made from (%s). Modded code is not supported: the build may crash."
	modCodeBack     = "Cancel"
	modCodeConfirm  = "Build anyway"
	summaryUpdSize  = "Update size: about %s"
	summaryKeeps    = "Keeps: %s"
	summaryChanges  = "Changes: %s"
	summaryNothing  = "Keeps: no tweaks"
	summaryRemoves  = "Removes %d game files from that build."
	summaryRemove1  = "Removes 1 game file from that build."
	doneWrongBuild  = "If the device has another version, the update refuses and changes nothing. Make a Fresh build then."
	failedFresh     = "This update cannot be made for that build. A Fresh build makes the complete installer."
	doneUpdateTitle = "The update is ready"
	doneUpdateFor   = "For %s with update ID %s"
	doneUpdateSize  = " · about %s"
	doneUpdatePut   = "Put it on the device"
	doneApplyHere   = "Apply on this computer"

	// Another release or unknown game files: a Summary line, then the
	// same question as modded code before the build.
	summaryUnknown   = "Your game's files are not ones this port knows. The build may fail or the game may misbehave."
	summaryTruncated = "Your game's main file looks cut short, as from an unfinished copy. Copy the game again if the build fails."
	releaseTitle     = "A different release of the game"
	releaseText      = "Your game is a different release (%s) than the one this port was made for (%s). The build may fail or the game may misbehave."
	unknownTitle     = "Unknown game files"
	unknownText      = "Your game's files are not ones this port knows: another release, a mod or a damaged copy. The build may fail or the game may misbehave."
	truncatedText    = "Your game's main file looks cut short, as from an unfinished copy. The build may fail or the game may misbehave. Copying the game again may fix it."
)

// Tweak words by the plan's key: the name on the device, what ticking
// the box does, and what leaving it does when the device has the tweak
// or not, what Clear does (D9), and what a new one is called.
type tweakText struct {
	name, made, keeps, none, clear, removes, renew string
}

var tweakTexts = map[string]tweakText{
	"hud_pack": {
		name:    "Sharper HUD",
		made:    "A new sharper HUD is made from your game files and replaces the device's.",
		keeps:   "Unticked: the device's sharper HUD stays as it is.",
		none:    "Unticked: no sharper HUD.",
		clear:   "Removes the sharper HUD from the device's build.",
		removes: "removes the sharper HUD",
		renew:   "a new sharper HUD",
	},
	"texture_pack": {
		name:    "Sharper textures",
		made:    "New sharper textures are made from your game files and replace the device's.",
		keeps:   "Off: the device's sharper textures stay as they are.",
		none:    "Off: no sharper textures.",
		clear:   "Removes the sharper textures from the device's build.",
		removes: "removes the sharper textures",
		renew:   "new sharper textures",
	},
}

// manifestWhere is where a target keeps the current build's manifest.json
// (D2): %[1]s is the data folder, %[2]s the app's name.
var manifestWhere = map[string]string{
	"steamos": "%[1]s/current/manifest.json",
	"windows": `%%LOCALAPPDATA%%\Programs\%[2]s\versions\<the version in current.txt>\manifest.json`,
	"macos":   "%[2]s.app/Contents/Resources/manifest.json",
}

// targetDevice is the computer a target installs on, inside a sentence.
var targetDevice = map[string]string{
	"windows": "the Windows PC",
	"macos":   "the Mac",
	"steamos": "the Steam Deck or Linux PC",
	"android": "the phone or tablet",
}

// applyPatchText is the apply step of an update (docs/bundle.md).
var applyPatchText = map[string]string{
	"windows": "Copy the folder to the Windows PC and double-click apply.exe in it: it updates the installed version.",
	"macos":   "Open the .dmg and double-click apply.command: it updates the app in Applications.",
	"steamos": "Copy the .tar to the Steam Deck or Linux PC, unpack it and run ./install.sh in a terminal: it updates the installed version.",
}

// updateSteps are the update Done page's numbered steps (docs/bundle.md),
// in Markdown for the program's name in bold.
var updateSteps = map[string][]string{
	"windows": {"Copy the update folder to the Windows PC.",
		"Double-click **apply.exe** in it. It updates the installed version."},
	"macos": {"Copy the .dmg to the Mac.",
		"Open it and double-click **apply.command**. It updates the app in Applications."},
	"steamos": {"Copy the .tar to the Steam Deck or Linux PC and unpack it.",
		"Run **./install.sh** in a terminal in its folder. It updates the installed version."},
}

// The Android target (android-build-anywhere D8): the SDK licence on
// Review and the install card on Done.
const (
	targetPhone        = "Installed on your phone over USB after the build"
	androidLicenseText = "I accept the Android SDK License Agreement"
	androidLicenseLink = "Read the Android SDK License Agreement"
	androidLicenseURL  = "https://developer.android.com/studio/terms"
	androidLicenseHint = "Building for Android downloads Google's Android SDK, which comes under this licence. " +
		"The build waits until you accept it."
	androidInstallHead = "Install on your phone"
	androidLook        = "Look for my phone"
	androidInstall     = "Install and copy the game"
	androidLooking     = "Looking for a phone…"
	androidInstalling  = "Installing the app and copying the game files (about a minute per GB)…"
	androidInstalled   = "Installed on %s. Open %s on the phone; it finds the game files by itself."
	androidFailed      = "The install stopped: %s"
	androidNone        = "No phone found. Follow the steps above, then look again."
	androidReady       = "Found %s, ready to install."
	androidUnauth      = "Found %s, but it has not allowed this computer yet: unlock it, tick \"Always allow from this computer\" and tap Allow on \"Allow USB debugging?\", then look again."
	androidOffline     = "Found %s, but it is offline: unplug the cable, plug it in again, then look again."
	androidNoPerm      = "Found %s, but this computer may not talk to it: on Linux, add a udev rule for the phone (your distribution's android-udev package), then look again."
	androidOther       = "Found %s (%s). Unplug it, plug it in again and look again."
	androidKeep        = "Installing again later keeps the game files and saves on the phone. Uninstalling the app deletes them."
)

// androidSteps are the phone's own steps before the first install, in
// Markdown for the setting names in bold.
var androidSteps = []string{
	"On the phone, open **Settings > About phone** and tap **Build number** seven times. It says you are now a developer.",
	"Open **Settings > System > Developer options** and turn on **USB debugging**.",
	"Connect the phone to this computer with a USB cable. If it asks what the USB connection is for, choose **File transfer**.",
	"Unlock the phone and tap **Allow** when it asks \"Allow USB debugging?\". Tick **Always allow from this computer** to skip this next time.",
	"On Windows, if no phone is found, install the phone maker's USB driver (search for your phone's name and \"USB driver\").",
}
