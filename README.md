# activity_tracker v1.7

A personal accountability system for Windows (v1.8). It tracks app and website usage,
blocks content, runs a work mode, enforces work and goal rules, and sends a daily
Discord report of any violations to a friend. Everything runs locally.

The real documentation is in `design_docs/` (local only, not in the repo)

You'll need to inspect the code base before using to confirm exactly what does and doesn't cause a vioalation discord message to get sent to your friend. The gui does a good job of warning if something gets included, but it's still a lot of features.

## Features
- **Work mode**: Entering work mode blocks every website and app not on the allowed list. It tracks mouse and keyboard activity and, after a few minutes of inactivity, uses a camera to check if the user left so it can pause or cancel work mode. Work mode auto-resumes if the program is killed in Task Manager (the program restarts itself if the user does that).
- **Lockdown**: Extremely hard to turn off. It will auto-restart within 1 minute and flag that as a violation.
- **Web monitoring**: A browser extension reports all URLs the user visits and categorizes them. It also blocks anything the user has put in the block list.
- **App monitoring**: The program reports all apps the user uses and categorizes them.
- **Web/app limiting**: The user can block apps and websites during certain times of the day or set daily and weekly limits on them.
- **Basic goal system**: Record long-term goals and subgoals. Subgoals have due dates the user must meet. The user proves a subgoal is done with an image an AI checks.
- **Work goals**: The user is required to reach a certain number of hours of work mode per day.
- **Photo checks**: Make your own checks for anything you can prove with a photo (go to the library every week, walk on the treadmill, the gym...): just give it a name, frequency, due time, example of a good and bad photo, and a prompt. it'll confirm  you have a good prompt via an ai check, and check your prompt against your test photos - then it's good.
- **alarm system**: link one of the photo checks to an alarm and have its check due time change to be due within 15 minutes of the alarm. send you photo proof to the discord bot (to make it easy). The discord bot will message you starting 7pm asking for your alarm time.
- **Pomodoro timer**: Set times and custom times. It works with work mode by self-pausing and self-resuming.
- **Violation reports**: If the user tries to cheat or does not meet a requirement, the program will create a message to send to someone the user chooses on Discord, such as an accountability friend. The message will say what the violation is. All messages are queued and sent at 9 am to avoid spam.
- **violation report joke or poem**: Optional: an AI is used to make a joke or poem relating to the violations that's also sent. You have to approve this via the discord bot to have it sent. otherwise it's not sent.
- **Phone notifications**: The user will be notified about different things. They will also be told when a violation happens and exactly what the Discord message will say.
- **Multiple-machine sync**: Use the program on multiple computers and they'll sync data.
- **Low compute requirements**: This program never causes spikes in computer usage, even with the human detection system (it just checks whether there's a person in the camera view).
- **Update Window Mode**: Since the program is so hard to turn off, the user can enter 'update mode' which disables the lockdown features for 4 hours. This counts as a violation and sends a Discord message because it's a vulnerability that can be abused.
- **auto wakes up your computer**: the code wakes up the computer around 13 minutes before your violation report goes out, so that it send it on time. then windows itself should put your computer back to sleep unless you start using it. 
- **Optional Secretcy**: The program never reveals any info about goals, checks, photos, or anything unless you approve it in settings. Only reason it'd be annoying to have everything you do sent to your friend with no context. example: the discord message will say like "subgoal #3" or "check #4", or you can set it to say their actual names.

## Layout

- `monitoring_system/` — the tracker, blocking, work mode, and accountability rules
- `gui/` — the local GUI, one file per screen; `gui/app.py` is the window (run with `python RUN_GUI.py`)
- `computer_app/` — tray app that runs the tracker at login; builds `ActivityTracker.exe`
- `RUN_ME.py` — runs the tracker in a terminal for testing
- `UPDATE_WINDOW.py` — `start | end | status` for update windows (stopping the tracker outside one is reported)
- `deprecated/` — the paused Pi server, phone app, and old goal list

## Setup

```powershell
pip install -r computer_app/requirements.txt
python computer_app/launcher.py
```

Then load the browser extension (see `monitoring_system/extension/HOW_TO_INSTALL.md`).
Secret files (API keys, goals, block list, allow list) live in a folder outside the repo.

## issues
- Windows security smart app control 
    1) The Pillow_heic library dll gets flagged. you can either turn off smart app control or you can't have this program use any heic photos. you have to make your phone take photos as jpgs or pngs. heic is super hard to convert, there are a few windows tools but it's just more overhead and harder than it sounds.
    
    2) it also blocks this apps exe that you build. so you have to run it as pure python. Here are the differences in doing that
        - In Task Manager it shows as pythonw.exe / "Python", not ActivityTracker.exe. For updates, follow the same routine (python UPDATE_WINDOW.py start, then end it), but the process to end is pythonw.exe.
        - Don't run build_exe.py on this laptop. It would create the exe again, and the next run of the install script would switch back to it.
        - If you upgrade Python to a new version (e.g. 3.15), run install_startup.ps1 -Lockdown again. The task points at this Python version's own folder.
        - Code changes still only need a restart, same as with the exe.

- You'll need to set up a few scheduled tasks in windows as the code describes

- Common bug: The code that wakes the pc up and puts it back to sleep needs to be handled carefully. There's an issue where in the first 30 - 60 seconds of waking, windows detect something else and think a human is at the computer which will cause it to stay awake for the pc's normal sleep time (this is x hours for most people). this can a usb connection sending a signal or anything really. We have to ignore input for a little while to avoid this.


# Documentation

## overall design
- This is made to break proof, almost every way to get around something is blocked, automated so you can't touch it, or is told to your friend so you get shamed.
- This has pretty extreme access to your computer, so everything is treated as super secret on the level of api keys. Even stuff like the names of goals or the names of photo checks aren't revealed anywhere except the gui (their names aren't in the violation report for example)

## Key Variables
- freedom time variable: Used by multiple features to basically mean the user is free to do what they want from that point on. in a sense, the system goes from strict control, to loose control at this time. For example, the system might block video games until this time, or push the user to enter work mode before this time. Each weekday can have its own (Saturday's is 5 AM).

- Time waster variables: you can set time limits on general things so the app ends them automatically once the time is hit. it should give warnings 30 minutes before and then every so often from the time limit. for example: a youtube or video game time limit. These are always on, outside of work mode, and are not turned off by the freedom time variable.

## misc info
- a week is sunday to saturday. it's not a rolling 7 day window
- violations queue together and are sent as one message at the report time. this prevents spam
- if there's no violation to send, the friend doesn't get a message at all.
- a photo sent over discord has no metadata carried with it.
- 2 exactly the same photos sent over discord have exactly the same byte pattern. so discord doesn't edit them in any way
- the same photo will hash different if sent over discord vs uploaded in the gui

## setup
- discord
    - you need to setup a discord bot that can dm you and a friend. so get your user id's and set the custom messages for the violations
    - you need to set your discord notification settings such that actually get pinged by messages. the bot will @ you

- files you need to make
    - an allow list for work mode
    - a block list that's always blocked even outside work mode
    - discord file containing the discord info

- download google drive desktop and make a mirrored folder that all your computers can see. the system will create and update files in that folder and that's how multiple machines talk to each other. if you don't do this you're limited to 1 machine and a bunch of the file paths will break.

- provide an ai api key

## The free pass
- The user can use a free pass to remove work requirements for that day. However, this has a 14 day cooldown.
- removes these requirements
    - to meet your minimum daily work requirements
    - the system will not push you to enter work mode
    - others, not sure what right now.
- does not affect 
    - photo checks
    - time water variables (like if you set social media to 2 hours a day, that limit still applies)
    - the violation report

## wakes the pc from sleep, and puts it back to sleep on certain conditions
- alarm system
    - wake up at 7pm to ask for your alarm time. back to sleep after 10 minutes
    - if no alarm time is given: wakes up at 11:50pm to check for an alarm time, back to sleep a few minutes later
    - wake up just before the alarm time, stay on 2 minutes after alarm time, back to sleep
    
- Sending the violation report 
    - wake up 15 minutes before the report goes out. the system has a 5 minute wait on things for the user to do any updates or variables to sync
    - the report system has different things happen in the 10 minutes leading to the report
    - sleep after the report sends. if the report fails to send, we still go to sleep. it will not stay awake all day trying to resend it, but it will try to resend it if it's woken up by the user.

## Pushing the user harder and harder toward a morning work session
- system will detect when the user first logs into the pc (not when it wakes up) after 4am, and from the time the user logs in, they have 1 hour before we start pushing them toward work mode. This means the user can be on the machine after midnight.
- At the 1 hour mark
    - reminders to work popup every 10 minutes
    - 2 hours after login a popup sites on top of other apps in a corner with no close or minimize button. if it's ended somehow it comes back after 10 seconds
- The requirement
    - one 30 minute session in work mode turns this feature off, but it must be 30 minutes or more.
- this feature also turns off at the freedom time.
- no discord violation message from this

## Photo evidence system
- there's a gui menu to add a 'photo check' for something. this is basically a routine you want and you submit a photo which is analyzed by an ai as proof you did it
- you can set anything in this system
- the example photos are saved in the shared folder in case they're ever needed again somewhere. if you delete a check then the photos are also deleted.

- walkthrough 
    - set the due frequency
    - optionally a due time (defaults to midnight)
    - can set it as beta which has looser restrictions but it auto exits beta after 14 days
    - only accepts jpgs. critically, it does not accept iphone HEIC photos because they're really hard to decode and windows security blocks many of the decoding tools for them. iphones can change settings so photos either are transfered as jpgs, or are taken as jpgs. 
    - user must give a example passing photo and a example failing photo
    - user must write a prompt that the ai will use to assess the photos
    - process
        - user writes a prompt (there are example prompts they can reference)
        - the system will send that prompt to an ai asking if it's good or not and if it meets the conditions
        - If that passes: the system will send the prompt with the example good and bad photos and see if the ai passes or fails them
        - if that passes: the check can then be saved and will start

- editing restrictions
    - once you set a photo check, it's very hard to edit it. 
    - name: can't be changed
    - example photos: can be changed but they cause your prompt to be retested
    - prompt: can be changed in beta, but it's a violation in normal mode and gets retested by the ai
    - day schedule: can be changed in beta, but not it's a violation in normal mode
    - due time: can be changed in beta, but not it's a violation in normal mode
    - deletion: a violation in beta and in normal mode. you can only delete soemthing in normal mode 1 month after it's made. this is so you're forced to make an actual effort. beta mode does not have the 1 month restriction.

## wake up alarm
- user can turn this on or off
- link to 1-2 tasks in photo evidence system. A linked task becomes a special task, it no longer uses its due time and instead links to the alarm time and becomes due daily.

## content blocking extension
- this is actually mostly separate and is a separate repo. the system just checks its running, but you can turn off this requirment
- this is a browser extension that blocks annoying content
    - youtube: the whole home reccomendation screen, suggested videos on the side of videos, the comment section, all youtube shorts
    - instagram: everything past I think 10 posts. this lets you still see actual friends updates but blocks scrolling. also it only allows 10 reels every 5 hours, but you can view reels you friends dm you
    - facebook: everything past I think 10 posts. this lets you still see actual friends updates but blocks scrolling. and all facebook reels
    - linkedin: the whole home feed, and news
    - amazon: the home page where it recommends products to you

## the monitoring extension
- required to run the program. this browser extension reports to the app every url you go to, and the system will return if that's an allowed or blocked url. url's are saved and you can view your monitoring history by category and time period. 
- works in private browsing mode

## Work Mode
- an ultra strict feature where everything (all apps, all url's) are blocked except what's on your 'allow list'
- you add work related apps / websites to the allow list and that's all you can do. you can add whole youtube playlists for music, and you can add subreddits but not actual reddit
- windows processes are allowed by default. so you still have your settings menus, task manager, notpad, etc
- you enter work mode via the gui, you must have a camera as it won't start unless the camera works and isn't blocked. if you don't use the keyboard or mouse (it does not see what you type, just that a key was pressed) for 3 minutes then the camera will take a pic and see if you're still there. this pic isn't saved anywhere. if you're not there then it pauses work mode and lowers work mode time by 3 minutes. this means you can get up and do something else and work mode will still have the correct amount of work time because pausing is automated. unplugging the camera exits work mode. blocking the camera pauses work mode.
- if you go on something not on the allowed list a full screen flashing warning appears and it closes the app or closes the browser
- exiting work mode has a 1 minute timer so you have to sit there for a full minute before exiting.

## the violation report (discord) and violation system
- all violations are queued together and sent to you friend at once to avoid spam. if there's no violation then no message is sent
- 10 minutes before report time: 
    - system will send the report to an ai and ask for a joke/poem (just for fun). this gets dm'ed to you and will only be included in the report if you repond to the dm approving it. otherwise it's deleted
    - you get a push notification saying what's on it
- a duplicate report gets dm'ed to you just so you can see it
- when a violation happens, you get a push notification saying what the violation is
- comptuers don't send the report unless google drive has been running for at least 1 minute (so it syncs)
- list of violations (as of December 17th, 2026)
    - Failing the wake up alarm task (not a violation during the first 2 days of setting the alarm, this is so you have time to set your discord notification settings)
    - Turning the alarm off
    - Failing a photo check task
    - changing a photo checks schedule
    - Changing a photo checks prompt
    - changing a photo checks due time
    - deleting a photo check
    - making a photo check again with the same name as a deleted one
    - Failing a subgoal
    - Not setting a new subgoal on completion of a subgoal within 1 day
    - Force closing the app
    - Starting an update window
    - Not setting a work goal for that day
    - Missing that days work goal
    - (beta) no long work day during the week
    - if using multiple machines: syncing issue caused by the other machines data being late by more than 1 day
    - if using multiple machines: syncing issue caused by the other machine not checking in for 7 days. so you need to use each machine at least once a week so we know the software is still running.


## discord
- you set up the bot as described elsewhere. it will dm you and a friend
- the bot is used by a lot of other features as the main way to communicate with you (also it uses popups on your computer).
- the code handles there being multiple pending questions by requiring you to use the discord respond feature if there are multiple messages. if there's only 1 message then you don't need to use the reply function
- bot only responds in set periods for functions. you can't chat with it, and you can't do any commands to bring it online. it's only looking at your chat with it when it needs a responce to something.
- for the wake up alarm only: it will close discord if it's open on your computer before sending the alarm message. the reason is if discord is open on your computer then the message will not do a phone sound or banner because it thinks your at your computer.

## pc vs laptops and multi-machine use
- the code is setup to have a pc as its main machine. pc's are easier to work with than laptops. You'd need to edit the code to have it use only laptop(s).
- the laptop will not wake from sleep for anything. this is because laptops are much harder and less reliable to do this. the pc handles all tasks that require waking from sleep

- violation report
    - TODO: I'm actually unsure the specifics of this. here's my understanding
    - pc sends it if it's checked in in the last 10 minutes 
        - does it stay awake to send it like the laptop does?
        - it wakes up if the laptop hasn't checked in and send it?
    - the laptop will send the violation report if its awake and the pc is off. if the report is due at 9am and the laptop is in use it will keep itself awake even if the user leaves it alone from about 8:42-9:30 so it can send the report and retry if it fails

- alarms
    - if the pc is off and the laptop is on, the laptop runs teh discord bot for that

- sync time issues
    - if you do something then put the machine to sleep right away, drive likely won't sync