"""CLI: the samples of the voices people choose from (A.259;
backend/utils/voice_samples.py).

    flask voice-samples
        which samples are missing and what making them costs. Changes
        nothing, asks nobody.
    flask voice-samples --make
        makes the missing ones, one paid request each to Microsoft with the
        server's key. Safe to stop and to run again: what is there is kept.
    flask voice-samples --make --again de-DE-SeraphinaMultilingualNeural
        makes that one again (the option can be given several times).

The voices can be chosen (GET /api/voices) once there are samples.
"""
import click
from flask.cli import with_appcontext

from backend.utils import speech_voices, voice_samples


@click.command("voice-samples")
@click.option("--make", "make_", is_flag=True,
              help="Make the samples; without it, only say what is missing.")
@click.option("--again", multiple=True, metavar="ID",
              help="A voice whose sample is made although there is one.")
@with_appcontext
def voice_samples_command(make_, again):
    """Make the voices' samples with Microsoft's speech service."""
    if not speech_voices.choice_is_on():
        raise click.ClickException(
            "TTS_ENGINE is not azure: there is no choice of voices.")
    unknown = [i for i in again if speech_voices.by_id(i) is None]
    if unknown:
        raise click.ClickException("Not on the list: " + ", ".join(unknown))
    voices = speech_voices.listed()
    missing = voice_samples.missing(voices)
    todo = [v for v in voices if v in missing or v.id in again]
    # The default first: without it the others can't be chosen from.
    default = speech_voices.default_voice()
    todo.sort(key=lambda v: v != default)
    click.echo(f"{len(voices)} voices, {len(missing)} without a sample. "
               f"To make: {len(todo)}, for about "
               f"{voice_samples.price_usd(todo):.2f} USD.")
    if not make_:
        if todo:
            click.echo("Nothing made. Run it with --make.")
        return
    failed = 0
    for voice in todo:
        try:
            seconds = voice_samples.make(voice)
            click.echo(f"{voice.id}: {seconds:.1f} s")
        except voice_samples.SampleFailed as e:
            failed += 1
            click.echo(f"{voice.id}: not made ({e})")
    click.echo(f"Made {len(todo) - failed}, failed {failed}.")
    if failed:
        raise click.exceptions.Exit(1)
