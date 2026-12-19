# Demo videos (each under 3 minutes, English, uploaded to YouTube as public or unlisted)

Judging asks: a live call working end to end; what it does, who it is for, how Twilio powers it.
Record the phone screen (or speakerphone + screen capture of the scoreboard / live board) in one take.
No copyrighted music. Real phone numbers on screen: blur all but the last 2 digits.

## Track 2: Refund Boss (target 2:30)

| Time | Picture | Sound |
|---|---|---|
| 0:00-0:10 | Title card: "Refund Boss. Beat the airline on the phone." | Voice-over: "Airlines owe passengers billions. Most of us take the voucher. Let's practise saying no." |
| 0:10-0:20 | Phone dialing the game number | Ringing, host intro (keep 6 s, cut the rest) |
| 0:20-1:05 | Desk 1 live: Margo offers a voucher, you say a wrong amount, she corrects you, you press 0, you say "six hundred euros under EU 261" | Live call audio, captions burned in |
| 1:05-1:30 | Desk 2 live: Dale's "safety" story, you point out crew scheduling, claim APPR amount | Live call |
| 1:30-1:50 | Desk 3 live (shortened): Priya's travel credit, you demand a cash refund under the DOT rule | Live call |
| 1:50-2:00 | Scoreboard page updating with "Passenger 14C" | Host reads the score |
| 2:00-2:25 | Architecture diagram: ConversationRelay per desk, handoffData, Connect action, referee | Voice-over: "The characters are an LLM, but it never decides who wins. A rules engine does." |
| 2:25-2:30 | Number + GitHub URL | "Call it. Don't take the voucher." |

## Track 1: Hold the Line (target 2:45)

| Time | Picture | Sound |
|---|---|---|
| 0:00-0:12 | Gate screen "DELAYED 5h" photo (own photo or plain graphic) | "Your flight is five hours late. What are you owed, and who has time to wait on hold?" |
| 0:12-0:50 | Phone call to Hold the Line + live board (/board) side by side | Agent intro, you describe the flight, engine result appears on the board: 600 EUR, EU 261 + Sturgeon |
| 0:50-1:00 | You say "please call them for me" | Agent confirms |
| 1:00-1:40 | Board shows: menu -> pressed 2 -> on hold -> human answered | Short cuts of the airline line: menu, hold music (Twilio sample), Margo answers, agent states the claim with the citation |
| 1:40-2:05 | Your phone rings / you are bridged in | Agent: "connecting you now". Margo confirms |
| 2:05-2:30 | Architecture diagram + accuracy chart (model alone 43.5% vs model + engine 97.0%, 200 cases) | "The model never invents an amount. The engine does, with the legal source." |
| 2:30-2:45 | Number, /call browser demo link, GitHub URL | "Hold the Line. We wait on hold so you don't have to." |
