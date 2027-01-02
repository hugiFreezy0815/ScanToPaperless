# Installs Tesseract and its language files for the Windows tests. Every download has a fixed version; Chocolatey checks
# the program, and the checksums below the language files.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$version = '5.5.3.20260724'
$commit = '88169441a5a6de8aa40939d709b3db1ab4270774'
$checksums = @{
    deu = '19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d'
    eng = '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2'
    fra = 'ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca'
    ita = 'b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827'
    osd = '9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff'
}

choco install tesseract --version=$version -y --no-progress
if ($LASTEXITCODE -ne 0) { throw "Tesseract $version could not be installed." }
$program = 'C:\Program Files\Tesseract-OCR'
foreach ($language in $checksums.Keys) {
    $file = "$program\tessdata\$language.traineddata"
    $address = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/$commit/$language.traineddata"
    Invoke-WebRequest $address -OutFile $file -UseBasicParsing
    $found = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($found -ne $checksums[$language]) { throw "Checksum of $language.traineddata is $found." }
}
& "$program\tesseract.exe" --list-langs
if ($LASTEXITCODE -ne 0) { throw 'Tesseract does not start.' }
