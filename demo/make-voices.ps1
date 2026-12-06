param([Parameter(Mandatory)][string]$Destination)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$lines = @(
    @('Mara', 'Send a little light across the valley.'),
    @('Kit', 'I see it now.'),
    @('Mara', 'Hold that signal till the morning.'),
    @('Kit', 'I can hear you coming through.'),
    @('Kit', 'Ringing in the wires.'),
    @('Mara', 'Carry us home.')
)
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voices = @($synth.GetInstalledVoices() | Where-Object Enabled | ForEach-Object VoiceInfo)
    $english = @($voices | Where-Object { $_.Culture.Name.StartsWith('en') })
    if (-not $english.Count) { throw 'Install an English Windows desktop speech voice to regenerate the sample.' }
    $mara = @($english | Where-Object Gender -eq Female)[0]
    $kit = @($english | Where-Object Gender -eq Male)[0]
    if (-not $mara) { $mara = $english[0] }
    if (-not $kit) { $kit = $english[-1] }
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    for ($index = 0; $index -lt $lines.Count; $index++) {
        $performer = if ($lines[$index][0] -eq 'Mara') { $mara } else { $kit }
        $synth.SelectVoice($performer.Name)
        foreach ($pass in @('guide', 'take')) {
            $synth.Rate = if ($pass -eq 'guide') { 0 } else { -2 }
            $synth.SetOutputToWaveFile((Join-Path $Destination "$index-$pass.wav"), $format)
            $synth.Speak($lines[$index][1])
            $synth.SetOutputToNull()
        }
    }
} finally { $synth.Dispose() }
