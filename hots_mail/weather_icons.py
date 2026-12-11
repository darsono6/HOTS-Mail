"""Animated weather pictures (Meteocons, "fill" style) for the Home page.

They used to be text characters (a sun, a cloud, a snowflake...), which depend on the fonts of the computer: for the
rarer ones Windows picked a font without the character now and then, and a white square showed instead.

The pictures are "Meteocons" by Bas Milius (https://meteocons.com, https://github.com/basmilius/meteocons),
"fill" style, taken from the npm package @meteocons/svg 0.1.0 and used under the MIT License:

    MIT License

    Copyright (c) 2020-present Bas Milius

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.

Each picture is an SVG file (with its animation) packed with zlib and written in base64, so the program needs no
files next to it. This module does not need Qt.
"""
import base64
import zlib

_PACKED = {
    "sun": (
        "eNqFVlFv2yAQft+vQPRleygGgzFsTaXVUteHbJPWNQ97qdzESa05dmQ7TfPvd2DAaTW3lcpx54+D+447ctE9bdBTWRyumucZ"
        "pogiFivzj9G6rKoZrpu6wOh5W9XdDD/2/e5zFB0OB3LgpGk3UUwpjcAHvvxwsUHlaoaXVZG356v8OJpu97VRlmULH60la1rw"
        "uoQtpQB5BMmJhj+M2hlmmiR+/31bfTzb5WXd0/uqrMH3PVM0vk+Ykp8w6vq2+VvM8Nm1+nrNFI7Cpr/yY2d23eX9IwL9u2SI"
        "6cyMKeGCMyTjQTKJpIAxkwmRiVTWkI4wmOoF5xlMuDAIjTyS26UcljpfxsBGGEz5guk/PprTY4aDaU6kVgnilNBE6UwLolIU"
        "K6JUypGWJJVajnpKtGBsRGvCWAxHYyTmVKCgc8JirUe8IJyyZK4UoQIiFILElGVKwmaUIZEQnsYSKUF0SuWoc5KCF4+OiYxT"
        "gQQnNNYCBZ0Nmzk010QnSsxfRfY2DYwawjLGKJCXGu4gDpekeJiLzIpkYDcgIUFmbXqjkwy29FnTI1TbxXp0F2AM6QTGG/Dw"
        "TpYcjy6mwLvNFhAYdJevgB9kFuxT6xxXDj93VLp0BeZ9voLu8uXhVmTBOrXKXYIBPn8V29tEWMpMHQUO3d23JMMY6sgYUnSa"
        "kWQBPJtCCrnzJWfTa0QoJWti6PQ+UL3Q75zOXT1PRLiYUxfX3uuAnioCXyQOPbA3dyUVUhxKbqokhzII+MkStw0goIekzF9G"
        "9g4L3JTSaRuS6LRFicyMvol5mGkapoygTZ42vxFpO2XGRl8BZnqrKSPO3z6YY9DFEgj3aQq6S5ODu+4TrBOrPEMDfO4JdGkK"
        "dPs0Bd2mKXSp0Fm9fXKdS7/Dz1/G9l8e8rrc5n3xu83rbt20W5T3fVs+7PviR76FZ6z3HzDqjzswtE0PeIye8mpfdOaFloIM"
        "wxcuTzSMVnt4OmWH0UOxKWuAwrQtdkXeZ82+7me4rFfFuqxL8BddXkQbOM84wKcOxPDEfmvzVVnUvX1IJx5f+FHAhuf7CFL4"
        "5/s5dkaQyhs3zt8dbA5B7Luivd3ly+JnfdcV5pHu+maHzHC+bKqmNaRdXV3HwpJmPzbrdVdAEAy/wo3kRi8PbywuKvML5fIf"
        "BOoPAg=="
    ),
    "moon": (
        "eNp1U01z2yAQvfdX7JBLezACgRA0Vg52ZnpKe0hz6cVDbCzTyKCRsJ38+y6K3caHHqT9YPX27WM1H48tHL07LeJrQxgw4KXO"
        "D4Gt77qGhBgcgdd9F8aG7FLqvxbF6XSiJ0Hj0BYlY6xADHL3ad6C3zRk3Tk7zIJvd+lf8iHGkKPept3fxKokkF3FqGBcgyhp"
        "pctlVdFS8xoqQZUxBmq0jHGoJRWyrsFUVJRVCTWWc6mWhqM1AnRF65ph3lButMp10hgNStJKKJ7jaikV1aKupmBqmJE1R2Qp"
        "pxiUoNpouZwCWVOttAYpkYNSINCWNWJeUf51EeswdJ9veutDYqvOBxRixbHdqmKafSEwpiG+uIbc1OXC3FeXxCyXrm3fkCEe"
        "wuYq/Tv6cMkXKKANfm+T+znYMG7jsAeb0uCfD8l9t3uETpcDAumtd/nThPUEjrY7OLzCmcoTmqwKu/3ofzzAezkMDREjgWfX"
        "ZgYM3cH1zqYlckkN8WHjtj74jL223fohbrDb2GfSBF7c2+PkYkcqS1wr1An4LXwIcJ550eJM0wvRRjTvqn0b7Ma7kKZV+Y+e"
        "uJS8IUoSeEMrcJdey3OM1igC7RnlCVkij8Pohsfert2P8DS6vI1jij3k12wdu4gD32i1FPeLSenpMG63o8NpObmuO19griuu"
        "KefMeZb8X9z9ATXt8/I="
    ),
    "partly": (
        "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"
        "+9gsoT+r8+OUc/8d+fovrJx3JA=="
    ),
    "partly_night": (
        "eNq9VT1z4zYQ7fMrduAmKQTh+yO2rjDPTgpdkhnnmjQenkRJjGmSQ1LW6d/ngZJsy+NcJilSSMRbAIt9u2+Bq/5pTU9lsbtu"
        "vs6YIEFShfRjtCqrasbqpi4YfX2s6n7GNsPQ/jid7nY7vtO86dZTJYSYwgf78N3VmsrljLV5N1T7yaJqtsv9pC7Xm4HRoirb"
        "SZsPmxnbdtX3FwmLexlsuA/Kqh9ett897F/Ap6apE0o7nw33ilEaasultIq04TYan2nNtfeejObSKUtGcG+1Iiu5kkaSiVxL"
        "bcnCHrTKjOfOp3nLg9aBjOIhREk2chNjJO2xz4eEbaYFl+EwJoUDhcBGzYMPbsRkHI82ZocxTjBWkopcBA9PltuAE95E/Mcp"
        "x2NK2rysB3FflXWRd69TQ/3QNQ/FjF14dR0/2pNhkpYu8nbGumZbL8/MfzZlfbJPkcC8Lh/zofi9y+t+1XSPlA9DV37ZDsUv"
        "+SNcD6cJRsO+LdLWAesZPeXVtkDlJ440GBKSJi5fj19PoC7bbsZ0z+hLsU4RCAy7oi3yIUMsw4yV9bJYlXWZfC/yavGpWeK0"
        "vk1BM3oo9nfjECdyo6BGJI7kJb0C4HM1XT9LJEs669k5PtPMaDmJBsVWTmkygRtvXOZQV6V8KpmTUpIXXEVvU/FRMB94kCgk"
        "ZqPRJguwQktkkgLgJSouscwaDj04CpFHockpHp0Jc0BvZCCn4dvoeRTcSDFiG2wWPVil5ZorD91JATu5wGOU/oi840IFnR1Q"
        "gEJ1tISd3mNNCEmpnuA4eq8Stj8j8mg12kGCGZgko0AUCsyFihTQHl7EUbU2qnSEdsJkSvMokWAHidu0PnCvXRzDk8ok8RqD"
        "aCVSYfUcMCpnEg5W24SDUSPGLpkBC2UdWceR77GbpIJ7dKOXDt2G8IQdu1IgzsxgfUwY4QikGF1qjI0JS9BJObYeXFE4p6Ob"
        "o5BjzoEDApq/Kew7vSW/2Vs37ub2NntuokcotKtKfGZMirGHRtH960YaDdVZL+GWvRQ00fj7n1vm5Q8ue3wOGfmpy5dlUQ/H"
        "+/vdewhvgEScntE+fQ2wOmJ8HYisj14+I1QEs+2L7q7NF8Wv9ee+SB3ZD01L6W+yaKoGrC+Cy/TH6zG742SzWvVFyjg7X3e8"
        "+MYqnIf8DQ7ybzi41K0iHInEA5EXI0CI/4nNrb71tzf/zOYotffZpJfxt9PV9eaZTMd2xWKgXblMT+n4TG+K9MQewUHzu00S"
        "y+j/5C6NjzVPz/WHvwBd6ybu"
    ),
    "cloud": (
        "eNq9Vk2P2zYQvfdXENpLe1iaQw6/mjhAV802B6ctsM2ll4Via71CvJIhyevsv+8b2cZ+NEmBAu3BFh+HHM3HexRfD/drdd/U"
        "+4vu87wwyiiySX6Fumk2m3nRdm1dqM93m3aYF7fjuP1xNtvv93rvdNevZ9YYM4OP4s13r9eqWc2L7r7ul9UwFmq5abbn22q8"
        "nRe7fvP9mWBzTcmn60Te/fC45+rTwyMoN91uNTwx1suuXVX9g5osYhCnj2sLhdH75HRy2SpOOmTHZQraMrNi1tknVpm0JQ6K"
        "nfY2q+y1oxgVe00xpDJn7YLJioNOxgRFhnQiVp40pYSSGKMjKe81u+AXAj2sQZuU00JWW/ITDuRLMqw5B1meLWNz1DAmzYHD"
        "EQXSMTKXR4Qoo89KNoaQVYjYn/MUBqcJ+3dRFoVcRmwN8TBpTFIh6cQMjFwoWcHepiivyCbaEtiSCxJANCGpaHQgPBFdYuQY"
        "HfyxQBuNX+A11nsrmBIFwRQi7AgtGy5leXTAFjE6UrAnoqi8QcWzUzHokBAOZ21sdGVER8h4xRH7yKmEkkrlo0STFRqHYJw0"
        "LvnAC2AvlZft2aXFi8b+eWLmxKlt1bSjud40bV31T7mlhrHvPtXz4izzT+4inSbO75qx7jcNHvOCTDEDnaq2uavG+o++aoeb"
        "rr9T1Tj2zcfdWP9a3cHFeDIUanzYniY22FKo+2qzqweRzrl7Bf28kgEYuevnhRsK9bFeNy3MGPb1tq7Gstu1eHXTruqbpm3E"
        "x7LaLN93KzgetpJJoT7VD1fTEJ41W8gSNVH0Sj0BCP31bP1cNtf27/K4dgeBSHuDnerMkUMZjCZr0QdhA5GwwoKDykXtwBF0"
        "gzyJNbPICbOWJjl5Ay/ZasIycMIYG1TKoJpTweocGD3LOjKBmQ6+2S2y0Uxmwj75MoPdVpY7MC4TWO5EA0nnDB4dEFhkbHLl"
        "ASUrJPAqTxyKKiXRR1RwnGO0gv07RJ69i6UDwSwykUmDKCwyN/bAtAiNW+TgwSi8Aprn0jqdCSUNGfOyHjpxIkKER5Cvg+jZ"
        "TXJi7xZORA29ACfvvODEdsLYRSWwsT7IYYB6ZykoWbjHURJFdozwjJQWBEecJY4gkwUjHCNHDorFfjqKQOUoNfYRuYoAXA4L"
        "NHKquQgGAS1eNPYLAqFvCuRteHt5Wf73AjloQ0Ty/+rjxR/8DngcKvJLX62auh0nuXzlMMHnj+YFyIRvnS3UAwAzJu3TSYCA"
        "Q2Z99PcBkSO23VD3V9tqWf/Wfhhq0eYwdlslf+fLbtOhCGcX5qIsf57qPBm7m5uhltoXz9cdzzFZN3se/Deyoa9kE0S3Jh2y"
        "cfmQzeOkpJb/VTaX7jJevv3nbI6k+3I2clP4/XSIvbg2yGv7ejmqfbOSq8V0V7mtm/XteAQH9u9vhTuT/5M7GR+7L3eWN38B"
        "z9FXQQ=="
    ),
    "fog": (
        "eNrVVU1z0zAQvfMrdtQLHKro+wPqHvA0cEihM4ULl45JlERTx/bYSkP/PSsn6RfDDZjhEEVvLT+/fdqVzoa7FdzFsHvf/igI"
        "AwZcuPwjsIx1XZCmbQKBH5u6GQqyTql7O5nsdju6k7TtVxPBGJsgBzl/dbaCuCjIsl0RmNexO+2qtC7Itq9fn2TMbrjT7sZL"
        "q948Lr++vX8EZd1uF8MLnGGmeozcCAI4v9SaCiMkKEeVVaY0jHIhLChGDeccLKPCWw3SUunAOuq45vmpV1KVDqOCK1CKaoYs"
        "XlCOy7SijAkDzlPPJBhBvVFuhtAq7sBI5FZy5hlVnI1YO116S5XIyyUV1nPgDONgHPWe2wOyhjLhZLlHTlAnvQZ801pc4zAJ"
        "7y0gsbdWZKw/onKvpS0lx8wwkxxkqEJg5kx4cJJyyzwIzEF7kT8hDVOlkNRzjeo8xvN6R600fpTHhQKpqVKolqMVWs4QemFU"
        "xk5LnbFTYsT4Fi8RM6ENaEPRb58N5QLpNaeWGwcK5bFsracMdZYK1/uMUQ5DizWapbTPmGM62WNtMVfcOCO9meFGjp4jdiho"
        "9mJjvx2LcaylropNYjd1bELVP60pGFLf3oaCnFyYi+m0PAZONzGFvo74VxDOyAQLarLCoWripkrhS181w7LtN1Cl1Mfv2xQ+"
        "VRvkSccHBNJ9dwzU+AqBu6rehmFsmXcMTiUODKty2xdEDgS+h1Vs8ClO+9CFKpXttsHPx2YRlrGJmWJe1fPLdoG8Q5ezIXAb"
        "7q/HKRJjPWE3YnEBfwdPAMrfqx+HfZ9c9WEeu5iqFNvmWb/MkAwO7aIYeP3RuadGiQs3ZQ9G7eIit6z8nXPHcJY4r7qC9JgV"
        "Nugfc1KObv5DI7NRv/jFH/zCVv1fDaPi71r2WIPIOuDfviE/9NUihiaNbv6mVfE+4QUx+aBlaO49AukxKJ4GETgMrg58X1E3"
        "KtsOob/uqnn43HwdQi71IbUd5OF03tYtmnAylVM7vRjbfHzYLpdDyPtBnq87nBLjcfBcPEbyjXV1rIoX11f+LHZcgsP2j9fl"
        "OsTVOh3A/rjarbPXI/+RLs8PfuVr8/wneq8cBw=="
    ),
    "drizzle": (
        "eNrVVsuO2zYU3fcrCM6mXQzN96MTB0jVcbtw2qCTdNHNQLFlmxhZEiR5HOfreyjZtWfQFmiTAikMUzpX5OW5514+XnSPa/IY"
        "i/139Ycp5YQTIX36U7KKZTmlVV0VlHzYllU3pZu+b76dTPb7PdsrVrfrieScT+CDvvzqxZrE5ZQu2/jxY4kxizI2103eb6Z0"
        "15ZfXyXM74U3/t4bIb85D7l7OJxBVta7ZfcMJ5hcnS33khK8vzaGSSsV0Z5pp21mORNSOqI5s0II4jiTwRmiHFOeOM+8MCJ9"
        "DVrpzMMqhSZaM8PhJUgm0M1oxrm0xAcWuCJWsmC1nwM6LTyxCr61mgfOtOADNt5kwTEtU3fFpAuCCA47sZ6FINwROcu49Cob"
        "kZfMq2AIRjqHPh5BhOAIHAfnZMLmRzAPRrlMCUSGSJKRg4VE5FwG4hUTjgciEYMJMk2hLNeZVCwIA3YB9tTfM6dsGOgJqYky"
        "TGuwFZDCqDlgkFYn7I0yCXstB4xRIgPm0lhiLIPeIQkqJNwbwZywnmjQ40nawDh4Zhr9Q8KgwyGxgVjahIQFwkkaG4dYkTir"
        "gp0jkYPmwB6E5s8S+9upIIdaavJY9fy+jFWRt5c1Rbq+rR+KKb26tbezWXYyXG9jX7RlxGNKBacTFNRkjSav4jbvi7dtXnWr"
        "ut2SvO/b+H7XFz/lW/jpTx8o6Q/NyVBiCCWPebkrumHZ3HByrdBwVOWunVLVUfK+WMcKX/HaFk2R91m9qzB9rJbFKlYxuVjk"
        "5eJ1vYTfrknRUPJQHO6GVzhGPWFForiIuCEXAPRH9kMzrpM3bbGITezzPtbVefn8AqWWbd10T5bQyQpX4ypCrblfA7/Qj78y"
        "r77Xf+i3j8u0ks+GRHGRN1PaIios0M+opDypKD6jimKU7cjyObm6yRexP1wwuRH4/VMimPZt3I7jsREZNN7cjPlK4v9pDo47"
        "GdbeJ+aAHKPA7P99Ppj+YjLy91T+VU7UmBNn/1858V9OTvwn5uS8vw0NxnZ4jDv+D22+jEXVDzn7i7MAlxYxpTad5By3mQOA"
        "CjDKSyOAh3F99PcO7MBp1xXtHUItfq7edUXaOLseNZGa60Vd1gj1aqZmbnY7nCPDx3q16op0ttCn/Y7H0HDePCUPS7oSvTnV"
        "3rP7UZoWW3pPjhU23Mk2RVxv+iMYz8P9Jik6+D+5S+9HvdLd7OXvTijlww=="
    ),
    "rain": (
        "eNrVVk2P2zYQvfdXENxLe1ia3x/dOECqrtuD0wbZpIdeFoot28TKkiDJ6/jf91GyY++iLdAmBVIsltYbkaM3b2ZIvuge1+Qx"
        "Fvsf6o9TygknQvr0T8kqluWUVnVVUPJxW1bdlG76vvl+Mtnv92yvWN2uJ5JzPoEP+vKbF2sSl1Pa5rGiZFHG5rrJ+82U7try"
        "26uE+b3wxt975fh35/l3D4czyMp6t+ye4QSTq7PlXlKC59fGMGmlItoz7bTNLGdCSkc0Z1YIQRxnMjhDlGPKE+eZF0akt0Er"
        "nXlYpdBEa2Y4vATJBKYZzTiXlvjAAlfEShas9nNAp4UnVsG3VvPAmRZ8wMabLDimZZqumHRBEMFhJ9azEIQ7ImcZl15lI/KS"
        "eRUMwUrnMMcjiBAcgePgnEzY/AzmwSiXKYHIEEkycrCQiJzLQLxiwvFAJGIwQaZPKMt1JhULwoBdgD3N98wpGwZ6QmqiDNMa"
        "bAWkMGoOGKTVCXujTMJeywFjlciAuTSWGMugd0iCCgn3RjAnrCca9HiSNjAOnpnG/JAw6HBIbCCWNiFhgXCSxsYhViTOqmDn"
        "SOSgObAHofmzxP5+qsahlhpUWM/vy1gVeXtZU6Tr2/qhmNKrW3s7m2Unw/U29kVbRvxMqeB0goKarDHkVdzmffGuzatuVbdb"
        "kvd9Gz/s+uKXfAs//ekFJf2hORlKLKHkMS93RTf0zA0n1woDR1Xu2ilVHSUfinWs8BaPbdEUeZ/Vuwqfj9WyWMUqJheLvFy8"
        "rpfw2zUpGkoeisPd8AjHqCe0I4qLiBtyAUB/ZD8MY5+8aYtFbGKf97Guzu3zFkot27rpnrTQyQpXYxeh1tRvwVzox1+ZVz/q"
        "T/rt4zJ18tmQKC7yBt2OqNCgX1BJeVJRfEEVxSjbkeVzcnWTL2J/uGByI/D3T4ngs+/idlyPjchg8OZmzFcS/09zcNzJ0Huf"
        "mQNyjAJf/+/zwfRXk5G/p/KvcqLGnDj7/8qJ/3py4j8zJ+f9bRiwtsPPuOP/1ObLWFT9kLO/OAtwYxFTatNJznGVOQCoAKO8"
        "NAJ4GNdHf+/BDpx2XdHeIdTi1+p9V6SNs+tRE2m4XtRljVCvZmrmZrfDOTK8rFerrkhnC30673gMDefNU/KwpCvRm1PtPbsf"
        "pc9iS+/JscKGC9mmiOtNfwTjebjfJEUH/yd36fmoV7qYvfwDRUbkdA=="
    ),
    "sleet": (
        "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"
        "LjqeLb6zWcf78tjgXaRlfSqu9zo/5qi+RXXW5AtOORZyM+vuAmvdRNIoM2ZJDmBnpVAq8dfAcBlEXnwXqeDo9KSbwKFnSwDd"
        "M+cHnLb+u2830/XN7uJw+gBquvn6MxJgV8mvbcjv7P4o/bWF7y52juYte2lseWzx5z83BTf+6fC2rIADiPjg+LhQbaHNH2fP"
        "y1Nooo49p9Sz55R69qy4Yc86vmHPdbnKnoE79pyoZ8/ALXsW2LJn4I49C27Zs+CWPeORtWPP+vvKnnV6w57L8it7ltu37Fms"
        "bdmz7K5lz8AdewZu2TOc07Fn4I49p9izZ+COPafQs2fgj7Jnud6y5xQ69pxCz57xGN2wZ6DKnvG1smd51F7YM7527Fk0hZY9"
        "J9ezZ+COPQv+CHvG5ZY9y8N7y56T7dhzMj17Bu7Yc8wde465Y8+AHXsG7tgzcMueATv2LLhlz4Jb9hy5Z88x37Nnndqw57L0"
        "yp7lzi17FtyyZ7G0Zc8xd+xZNtayZ7ilY8/J9OxZccOedfw9e66rVfa83Kyy52pLZc/V1sqe614W9ly3WtlzdUVlzzHfs+fq"
        "wIU9V/9W9lz9X9lzPZ/Knpfjq+y5nm5lz/X0K3tegqOy5xo6lT3X0KrsuYZeZc8amQ171sht2LMGdsOeS/z/nj1rnjTsWfNo"
        "Zc8lzVb2LGnYsueSocqeRcUT9lxSOSyXOvZcasDKnkuJWNmzlpCVPZdK83v2rBWpYc9asRr2XCtaZc9a8Rr2XCriyp5Lwbxn"
        "z1pPV/Zcyu3Knks5XtmzluuVPZdqvrLnUu1X9lyawcqeS7NY2XNtJpU912azsOfaiyp7Lr1qZc+lla3subS6lT3XVljZc995"
        "f3mKA+/Ys8RDw54BO/YM3LFn4I49C27Ys0Rly54Ft+xZcMueBbfsWXDLnmX5lj2LOS17FnMb9iyba9lz8j171tazsmfAlj0j"
        "7Dr2LNHbsmfgjj2n0LPnFDr2LLBlzxLVLXsW3LJnwS17FtyyZ8Etey7rr+xZzGnZs5jbsGfZXcueZfMte5b0btmz+K5lz33g"
        "fCnsmb4c9kyfnz37wp6515550J550J550J550J550J550J550J6515550J550J550J550J550J6515550J550J550J550J55"
        "0J550J6515550J550J550J550J5p0J7pE9ozDdoz9dozDdozddozrdozrdozrdozDdozDdozDdozDdozfVx7pl57pkF7pl57"
        "pkF7pkF7pl57pl57pkF7pkF7pl57pkF7pkF7pkF7pkF7plV7pkF7pkF7pkF7pkF7pkF7pl57pkF7pkF7pkF7pkF7pk57pkF7"
        "pl57pkF7pkF7pl57pkF7pkF7plV7pl57pkF7pkF7pkF7pl57pkF7pkF7pl57pkF7pkF7pkF7pkF7pkF7pkF7pk9ozzRoz9Rr"
        "zzRozzRoz7Rqz7Roz7RqzzRozzRozzRoz9Rrz/QJ7ZkG7ZkH7ZkH7ZkH7ZkH7Zl77Zl77ZkH7ZkH7Zl77ZkH7ZkH7ZkH7ZkH"
        "7ZkH7Zl77ZkH7ZkH7ZkH7ZkH7ZkH7ZkH7ZkG7Zl67ZkG7ZkG7ZkG7Zl67ZkG7ZkG7ZkG7ZkG7ZkG7ZkG7ZkG7Zl67ZkG7ZkG"
        "7Zl67Zl67ZkG7ZkG7ZkG7ZkG7Zl67ZkG7ZkG7ZkG7ZkG7ZkG7ZkG7ZkG7ZkG7Zl67ZkG7ZkG7ZkG7ZkG7Zm+QO3Zfjnas/3D"
        "2nPzpse/dph7vL7p3+ioV9cXOhArKJrNKzHmm/jNd+H+lZi7wwt5OWu9IFu/2N2cbY4w8cV//+nmi3m2+VxPNvdnUP9bIPzR"
        "M/jfPm2GL+dpM3z2M1keNqUJ/z+dCX85Z8Kfo4atH5h7i3/KS3x/O+5eHPZXJz2zT7zet5l+s2cbEWGN4c30AcBnXHTtRQDG"
        "xVfLej/DOtj07nZ//BFb3f/z6ufbvRTO2xNiQj4eXlxfXmOrD574J/Tke301UH+8fvnydi+vC276ccubhfoKYW88rshbrj/U"
        "2BteeZXbHvcXp2mJMH3J9vX+8Or1aQGlWd69Fo/q+nU5+b74S162/frfq2sYKQ=="
    ),
    "snow": (
        "eNrNmk2TG7cRhu/5FVPUJTlohO9uRF4fwljJYZW4yrYOvqhoiZJYWpFbS8pr/fu83RjsALB0SNkHlcsrvkMMBh/djYdvzTfn"
        "X99Ovx729/84/Xa1MZOZrGP5fzO9OdzcXG2Op+N+M/324eZ4vtq8u1xu//7kyf39/Xzv59Pd2yfOGPMEfWy+/cs3b6fD66vN"
        "+Xi630yvbg63j293l3dXm493N399JNq8tBz5JXMyf1vb//D+0yq2N6ePr8+DFildrVdeus2Ez89jnF1yfgo8Bwppm8xsnaMp"
        "mDlZaycys8sUJ0+z54l4ZhutfJuDD1vGVWfDFMIcDXrJbrZoFsNsjEsT5zkbPyU35xT4GpKC5Sl59B38dTZzsEZ15LjNNAcn"
        "zf3sKNvJGlyfEs85W1oUpdk49tui2M3sc5xwJxHaMCaRM03oOBM50fHfGHmOnrbeYmaYiVw0GIXDzI3LE/vZksmTwxxidvII"
        "n0zYOj9nGzG6jOvSnmfyKevwrAuTj3MIGK3FUkR/DZldCqI5+iiag1ONu+wW2riYpphmrHeWBbUO3Uc7k008BQzPyNLm2WCc"
        "24D2WTSGY7DEEYsVYhZtMR1Z40iYKzYu+ZyusZG65tCMAV0PG/tzjUaNpdvd4XgxL28Ox/3uro2p6Xy5O73fX20efZe+e/Zs"
        "Wy88/nC47O9uDvjnamPN5gkC6slb/NkdDx92l/2Pd7vj+c3p7sO0u1zuDr98vOz/s/uAfi71i810+XRbL9zgls306+7m4/6s"
        "OfPUTI89/hhE5ce7q40/b6Zf9m8PR3yLj3f72/3usj19POLxh+Pr/ZvD8SBdvNrdvHp+eo1+z7cym830fv/pB/2IjhFPSEcE"
        "12SfTo3A8Mvo9U/Jk+/v9q8Ot4fL7nI4HZvcQi6+udm935+7HHq4jM5KHjlsB1sJPZ+wG9h18lEyIBHFLXSgHEQ7j11SzUmC"
        "kRLTpO2RCtDeBXtdu0OCJR9wv0M/yCzoyCZO0BSJVBvKotlFJzo4K805SwIiPz3mDZ0DggHa+UCqyWr3KFRB2uectXvjnJ2i"
        "RzARvk/IAVvu1/7SzMZpc2InMmUUu9K96siUdDSMmIYOuE3aE3n93sljZHbM2p2NWYfjyWl7iySR9jaSSBMwKSxOdqTNDcWg"
        "KeORQtKcZbHNHB3p7Xi630Lb7HX0MeIxSClahuMlRaF98Nq/zTm+4IDFw7Tkupd2YU4GhQjahSjSZxQAyUwm1c4zMhSVyYsy"
        "HDXvyKJ8cNCU09UM0sbJfpWrJuW83oC6JHXkoTsUsRh4fRy2PrlmNNC4bRnsi2XwcptUYJ0ba3lgw8vcMQboQKbsHIXrIFUh"
        "ubJ00WuVIRfK0iJQUMhRtbgsvdb15MpCGYvWAQXb+rJvHOVr5xKVfZWFDvPydciluYll37AN2ptxlkrYWG2OKHMlqgxWwEuU"
        "6cOzwUphABqQJpdbmUvAkl26jiWgvXZttSsJeKftLQXNj2AzS3uHxCj5ghFD+5IfKKI67aAjk3TzTpYpSaRoOtokyxSdCSVd"
        "E0YuWmYq6Yzt1fa5ZHu8rr1pLQi0XR6mxx3rs3UsohEBD2OFlpzf1rlAp6SLrFOFpBTiw1JAM0oGmi/nHc6KZQGzRYjxw/pC"
        "2kxuW9cf2pvkp7o/0NjWWLcPEmuUtnV3oRG3ZZGW73HquhocInOK2xo60HLeTjW0RDuva6ahJ+2tS9cambIMci67vNXITdp9"
        "CLLlEtilv0QuLfGv9+Pcyy+ynNuytZInyHZoL4e/5lEUmQxqVEmzJJqSBCXSkIw2zzZoWiJDMQ39iPs0aZHKYbmUvXFra60B"
        "tPamJcKtT5MSQutYtNLkaRnrizL2uNWKFHWuKbGftGIZXUsUJp5qRdO1Ce5aK16wZe08b0tFLGvtghZUFExf1j6Welo2CnGx"
        "LeVWW3NYDg8UUF1JUzQzlX2nvC3VPJSwWKo7cShhU6p7jTKkFg4PPSx8ibq8HBaZS1TK5JbDRgPWbetZpPEctfjjrlzCPbnl"
        "KAslHbLflqMul3RxOlo9CjWdsh59zcn783NsOA4Fvd9wslpXXelfJgsZsxT5LGFrRYcclVVlONLc56AndfJRy65HvRUdWKPQ"
        "SapBIqeTll89i/JsE2l3zjntHlyv0egEE1E5GByo7VPUgx6z0PYeyalUaqOGa1B0ZjkSg7SPChIIWzlEMLlo9CBHOVe6s6BS"
        "0cSs0R2y1jEyBf44lHNeKgzCzvpSBSUnNHop6t05ez3hgrH6cJzD2h5Yr4PFJK20T6UKeqyNfJ0UA2TspTnpWSRzc3qeasXS"
        "udtyDlPUuSI+FHVx4tmydjZre19+NngXaemfytJ7vT/mqGuL6qzJF5wyFnIz6+wCa91E0igZsyQHtLNSKBX8NTBcBsjL2kUq"
        "Ojrd6SZw6MUSQA/k/IjT1v/zH5vpdLt7dbh8Appuvv0TAdhV+LUN/M7uj+KvLby7jHMc3jKXZixPLf77/4eCB/94+FB6wAZE"
        "/OH4tKC2YPPn6Xn5FZqoo+eUenpOqadn1Q09a/uGnmt3lZ6hO3pO1NMzdEvPIlt6hu7oWXRLz6JbesZP1o6e9fuVnvX2hp5L"
        "9ys9y+NbepbRtvQss2vpGbqjZ+iWnrE4HT1Dd/ScYk/P0B09p9DTM/Rn6Vmut/ScQkfPKfT0jJ/RDT1DVXrGx0rP8lN7oWd8"
        "7OhZPIWWnpPr6Rm6o2fRn6FnXG7pWX68t/ScbEfPyfT0DN3Rc8wdPcfc0TNkR8/QHT1Dt/QM2dGz6JaeRbf0HLmn55gf6Flv"
        "bei5dL3Sszy5pWfRLT3LSFt6jrmjZ5lYS89Ylo6ek+npWXVDz9r+gZ5rb5Wel4dVeq5jqfRcx1rpuc5loec61UrPdSkqPcf8"
        "QM91ARd6rutb6bmuf6Xnuj+Vnpftq/Rcd7fSc939Ss9LcFR6rqFT6bmGVqXnGnqVnjUyG3rWyG3oWQO7oecS/7+nZ82Thp41"
        "j1Z6Lmm20rOkYUvPJUOVnsXFE3ouqRyWSx09lxqw0nMpESs9awlZ6blUmt/Ts1akhp61YjX0XCtapWeteA09l4q40nMpmA/0"
        "rPV0pedSbld6LuV4pWct1ys9l2q+0nOp9is9l8NgpedyWKz0XA+TSs/1sFnouZ5FlZ7LWbXScznKVnouR91Kz/UorPTcn7w/"
        "P8eGd/Qs8dDQM2RHz9AdPUN39Cy6oWeJypaeRbf0LLqlZ9EtPYtu6Vm6b+lZhtPSswy3oWeZXEvPyff0rEfPSs+QLT0j7Dp6"
        "luht6Rm6o+cUenpOoaNnkS09S1S39Cy6pWfRLT2LbulZdEvPpf+VnmU4LT3LcBt6ltm19CyTb+lZ0rulZ1m7lp77wPla6Jm+"
        "HnqmP5+efaFn7r1nHrxnHrxnHrxnHrxnHrxnHrxnHrxn7r1nHrxnHrxnHrxnHrxnHrxn7r1nHrxnHrxnHrxnHrxnHrxnHrxn"
        "7r1nHrxnHrxnHrxnHrxnGrxn+oL3TIP3TL33TIP3TJ33TKv3TKv3TKv3TIP3TIP3TIP3TIP3TJ/3nqn3nmnwnqn3nmnwnmnw"
        "nqn3nqn3nmnwnmnwnqn3nmnwnmnwnmnwnmnwnmn1nmnwnmnwnmnwnmnwnmnwnqn3nmnwnmnwnmnwnmnwnqnznmnwnqn3nmnw"
        "nmnwnqn3nmnwnmnwnmn1nqn3nmnwnmnwnmnwnqn3nmnwnmnwnqn3nmnwnmnwnmnwnmnwnmnwnmnwnukL3jMN3jP13jMN3jMN"
        "3jOt3jMt3jOt3jMN3jMN3jMN3jP13jN9wXumwXvmwXvmwXvmwXvmwXvm3nvm3nvmwXvmwXvm3nvmwXvmwXvmwXvmwXvmwXvm"
        "3nvmwXvmwXvmwXvmwXvmwXvmwXumwXum3numwXumwXumwXum3numwXumwXumwXumwXumwXumwXumwXum3numwXumwXum3num"
        "3numwXumwXumwXumwXum3numwXumwXumwXumwXumwXumwXumwXumwXum3numwXumwXumwXumwXumr9B7tl+P92z/sPe8vu6h"
        "f3DvGf+UF2D+dbd7fdgfL0rXX3g1ZjP9Zq82YmAYw5vpE4TPuOjaixCMi2+X/n7C6DCmj+f93Q+Y6v6/x5/Oe3mN5Hw53U7y"
        "5/Gr080JU330zD+jZ9/pazX65enNm/NeXrXZ9O2Wt3L09Zt+8Lgib4h9X38lDK+LyWPv9q8u0/3htbxSpu+nvdsf3r67LKIE"
        "2v07WVHtv3Ynn5f1kvfUvv0fSaqN+g=="
    ),
    "storm": (
        "eNrVV0tv20YQvvdXLJhLe/Bq3486CmCrcX1Q2qBOeujFYCRaIkyRBElZ9r/PNyQVP2C7rZMCKQwv+Q3J2Zn5ZnZGr9urFbvK"
        "s91xdT1NBBNMqkD/CbvIi2KalFWZJex6U5TtNFl3Xf3zZLLb7fhO86pZTZQQYgIdyZsfXq9Yvpwm3XpbLrOm7apm0x40aV4m"
        "bFHk9UGddutpsm2KH18RFucy2HAeo9Y/3X59dnlzC2ZFtV22DzBBUnUrOVcJw/07a7lyyjITuPHGzZzgUsEbI7iTUjIvuIre"
        "Me25DswHHqRV9DQabWYBUiXxteFWKM2i4lIHyazhQijHQuRRaMmc4tGZMAf2RkbmNLQbPY+CGyl6bIOdRc+NEpag8lEyKSBn"
        "LvAYpR+Rd1yooGcDCooHHS3Dl95DcYAbMXoGxdF7TdiewvZodZxpCd/gCwmFDEzBd4F3NJceRig4YaOmHbQTZqY0j9LCuAg5"
        "vR6411721kllmLbcGHJOIhhWz4GjcpZwsNoSDkb1WLsoZ8BC2cCs407pSCGVCvqt5F46hBzmCQpu5AJ2zgzej4Rhj5CGWQTL"
        "OElYWu0pyNbHQNQ5Hd0cVCLonnCAQfMH1P61z84+m2rkWCfOi7zM0uZuVrG2a6rLbJq8euvenpzM9oKDTd5lTZHjMk2kSCZI"
        "qckKS1rmm7TLPjRp2V4gf1nadU3+adtlv6Ub6On2DxLW3dR7QYFPEnaVFtus7WvoULADjUUgL7fNNNFtwj5lq7zEU9w2WZ2l"
        "3azaltg+R7Fc5GVOKhZpsXhXLaG3rcmbhF1mN2f9LRQjn1CeSC4mD9kdAPMH6/tlqJT3TbbI67xLu7wqbwvoD0Rq2VR1e6+I"
        "9lKoGupIIY/+jPZO/MSRPfrFfInfLl9SLd8KyMRFWk+TBl6hRL9hJNU+ivIbRlEOYRutfGhcVaeLvLu5Y8mhxN+/NQTbfsg3"
        "w/c4iiyWYA8Hvij4j3IwnmXOfC0HbPQCu//3fHDz3TDyvCkv4kQPnNBx+3/iJHw/nISv5OTh+TbPV+uuzMvVvYPsi5QdV0U3"
        "koZO5FWkzmvn1JutIxq5MJJg/wzQe2VPfd915mhq6FXUsj26j5pjjjABzTRKNDPpCTvpFDVmI6I6tYr7Xp3g2tq+yUPXsO8j"
        "nUo+26lO3FFQ+qlO9c/J6Km48y9HWtSLDi9FpGj0NCQGFkLWY3Ekcv4psqCuxWXw99cmXeZZ2fVUPdGzMWnKaeJo5BIxYTcA"
        "GtdrdVcIEHBdjfo+wmCYuW2z5gxRyH4vP7YZ5QVG0JrRcrCoiqqh4OoTf/K27/f9w+rios0ossn998ZxoZ8L7hv/jDfyaW8s"
        "zdPkjMPEp70fPAoGE6Mxg0ce86L16mVu+WOlj//erTG3HneLZvL3+0p6MKDTtpgoOjYecP3vg3VG5TaCIcl3a8qdXv9eHd2P"
        "aUC/E958BpoEnzs="
    ),
    "drop": (
        "eNptU01P4zAQvfMrRuYC0tb1R+w4S9MDBe2JXWlZ9rAXZFq3WKRJ5Lgt/HvGbroCiUPs8fPM88y8yWzYb2Dv3eG6e60JAwZc"
        "mPQRWPumqUnbtY7A67Zph5o8x9h/n04PhwM9SNqFzVQwxqbIQeZnsw34VU2C9e0qdP0RicG2w7oL25pks7HRXeiCqm+4iEsy"
        "H6N+n6K+jpjkkMkYczbrbXzOcX/dMnaBAJp3yQdkQStWikXJqFDcQCGp5oWAEnHNJShGS1ZoKA3eGwNK00opvjCcaikr0JJK"
        "JUowEsm0oYaX5nhABl4WZpEPpqBG6QxWpjJQZfeUQLIWqqCMM32ECzUGSHG0T0z5kN6QDL1KKrXO75dc5TwLLnJ+pdSZUaZ8"
        "ERdYhsFrw3N5Qkv4WPu/k3a70Fyc99jZyB4b3zobHrlR5lHI4pLAEEP34mpyzm+K2xtzAiZbH11oPG414YxMsd3TzXxmW79F"
        "Kf6c5AEbY/BPu+h+2q0bxUoXKOFbj8CwtA2Ozt42O4ezw4FfcYorxR04SrYLNZEDgSe38S0OH5rB9c7GRbdr8XGcCLf2LaZD"
        "ALmWd90q0fapFAIv7u0+m8hNUWAGVOHkXsGHAwG7Wvno9ylut8VaUilnxwXJB9yOjfkR7Mq7Nuah+rpl+BfwmqRGE3hDKyPi"
        "P4JWhchmJHrAvDGz3eDCfW+X7lf7MLg0ukPsekjLZNk1HbbgXCgtb69zo/Nlt14PLjWffPYbdcqCfM46IWM56WecvwNbFBFX"
    ),
}

KINDS = tuple(_PACKED)
_unpacked: dict = {}


def data(kind: str) -> bytes:
    """The SVG file of a picture (an unknown kind gives a cloud)."""
    kind = kind if kind in _PACKED else "cloud"
    found = _unpacked.get(kind)
    if found is None:
        found = _unpacked[kind] = zlib.decompress(base64.b64decode(_PACKED[kind]))
    return found


def svg(kind: str) -> str:
    return data(kind).decode("utf-8")
